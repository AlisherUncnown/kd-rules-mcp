"""Общее состояние сервиса: кэш структур, рабочая папка, пути и блокировка правок."""

import sqlite3
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from kd_rules_mcp.authoring.edits import EditResult
from kd_rules_mcp.authoring.workspace import RulesProject, RulesWorkspace, normalize_relative
from kd_rules_mcp.errors import (
    Kd2Error,
    RulesFormatError,
    StructureNotFoundError,
    WorkspacePathError,
)
from kd_rules_mcp.kd2.model import ExchangeRules, RegistrationRules, RulesDocument
from kd_rules_mcp.projects import (
    Catalog,
    LocalSettings,
    load_catalog,
    load_local,
    project_rules_dirs,
)
from kd_rules_mcp.service.paths import Settings, _is_absolute
from kd_rules_mcp.service.views import counts, edit_view
from kd_rules_mcp.structures.handler_modules import ABSENT, HandlerModules
from kd_rules_mcp.structures.store import LoadResult, StructureStore
from kd_rules_mcp.validation.exchange_plan import plan_name_from_path

# По выгрузке не видно, что сделано с расширением в базе.
_EXTENSION_NOTE = (
    "по выгрузке не видно, включено ли расширение, снят ли у него безопасный режим и включена ли в "
    "правилах отладка обработчиков (при ней исполняются процедуры обработки)"
)


def _handlers_view(handlers: HandlerModules) -> dict[str, Any]:
    """Чем база исполняет обработчики КД 2: способ, расширение, причина и замечания."""
    view: dict[str, Any] = {"mode": handlers.mode}
    if handlers.text_extension:
        view |= {"extension": handlers.text_extension, "note": _EXTENSION_NOTE}
    if handlers.reason:
        view["reason"] = handlers.reason
    if handlers.problems:
        view["problems_total"] = len(handlers.problems)
        view["problems"] = [item.text for item in handlers.problems[:5]]
    return view


class ServiceBase:
    """Настройки, кэш структур, рабочая папка и помощники, общие для миксинов."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.store = StructureStore(settings.cache_dir)
        self.workspace = RulesWorkspace(settings.workspace)
        # Проекты правил меняются на месте — вызовы, которые их трогают, идут по одному.
        # Снимок пишет `RulesWorkspace` из этих же вызовов, под этой блокировкой.
        self._lock = threading.RLock()

    def _edit(
        self,
        operation: Callable[..., EditResult],
        project_id: str,
        kind: str,
        key: str,
        *,
        fields: Mapping[str, Any] | None = None,
        owner: str = "",
        source_structure: str | None = None,
        target_structure: str | None = None,
        group: str | None = None,
    ) -> dict[str, Any]:
        with self._lock, self._sides(source_structure, target_structure) as (source, target):
            rules = self._exchange(project_id)
            # `group` передаётся только из `rule_create`: у `update_rule` такого параметра нет.
            extra: dict[str, Any] = {}
            if group is not None:
                extra["group"] = group
            result = operation(
                rules, kind, key, fields, owner=owner, source=source, target=target, **extra
            )
            return self._edited(project_id, result)

    def _edited(self, project_id: str, result: EditResult) -> dict[str, Any]:
        """Успешная правка документа проекта: помечает его изменённым, пишет снимок, отдаёт итог.

        Отказ правки сюда не попадает — снимок остаётся прежним.
        """
        self.workspace.mark_modified(project_id)
        return edit_view(result)

    def _document(self, project_id: str) -> RulesDocument:
        """Документ проекта. `get` разбирает снимок, если его ещё не читали."""
        document = self.workspace.get(project_id).document
        if document is None:
            raise RulesFormatError(f"Проект «{project_id}» не загружен из снимка")
        return document

    def _catalog(self) -> Catalog:
        return load_catalog(self.settings.projects_file)

    def _local_settings(self) -> LocalSettings | None:
        """Личный `projects.local.yaml` рядом с общим файлом; сервер его не видит — `None`."""
        path = self.settings.projects_file.with_name("projects.local.yaml")
        if not path.is_file():
            return None
        return load_local(path)

    def rules_dirs(self) -> dict[str, Path]:
        """Папки живых правил проектов на сервере (запись разрешена): `KD2_RULES_DIRS` или
        `rules_dir` проектов от их папок; нет файла проектов — пусто."""
        if self.settings.rules_dirs:
            return self.settings.rules_dirs
        if not self.settings.projects_file.is_file():
            return {}
        return project_rules_dirs(self._catalog(), self.settings.project_dirs)

    def writable_dirs(self) -> list[str]:
        """Каталоги, куда сервер пишет, — путями агента (для ответов и ошибок)."""
        folders = [self.workspace.root, *self.rules_dirs().values()]
        return [self._host(folder) for folder in folders]

    def _exchange(self, project_id: str) -> ExchangeRules:
        document = self._document(project_id)
        if not isinstance(document, ExchangeRules):
            raise Kd2Error(
                f"Проект «{project_id}» — правила регистрации, а нужны правила обмена. "
                "Правила регистрации строит registration_build, читает rules_get"
            )
        return document

    def _paired(
        self, document: RulesDocument, project_id: str | None, rules_path: Path | None = None
    ) -> ExchangeRules | RegistrationRules | None:
        """Вторая половина комплекта для `rules_validate` и `rules_save`.

        Правилам регистрации — правила обмена (покрытие ПВД), правилам обмена — правила
        регистрации того же плана (режим выгрузки узла для `structure.pko_ref_only`).
        Исполнитель берёт ПРО по плану узла (БСП:3551-3552); правила корреспондента
        исполняются в другой базе, и ПРО этой стороны к ним не относятся. Поэтому отказ,
        если путь правил называет другой план или файл — правила корреспондента.
        """
        if not project_id:
            return None
        if isinstance(document, RegistrationRules):
            return self._exchange(project_id)
        paired = self._document(project_id)
        if not isinstance(paired, RegistrationRules):
            raise Kd2Error(
                f"Проект «{project_id}» — правила обмена; к правилам обмена в "
                "exchange_project_id передаются правила регистрации того же плана"
            )
        if rules_path is not None:
            path = Path(rules_path)
            # Файл комплекта БСП или макет плана обмена в выгрузке конфигурации.
            if "correspondent" in path.name.casefold() or any(
                part.casefold() == "правилаобменакорреспондента" for part in path.parts
            ):
                raise Kd2Error(
                    "Правила корреспондента исполняются в другой базе: правила регистрации "
                    "этой стороны к ним не относятся — exchange_project_id не передавайте"
                )
            plan = plan_name_from_path(rules_path)
            if plan and paired.exchange_plan and plan != paired.exchange_plan:
                raise Kd2Error(
                    f"Правила обмена лежат в плане «{plan}», а правила регистрации проекта "
                    f"«{project_id}» — плана «{paired.exchange_plan}»"
                )
        return paired

    def _require_structure(self, structure_id: str) -> None:
        """Структура есть в кэше; иначе ошибка со списком загруженных."""
        if not self.store.exists(structure_id):
            known = ", ".join(self.store.ids()) or "кэш пуст"
            raise StructureNotFoundError(
                f"Структура «{structure_id}» не загружена (загружены: {known})"
            )

    @contextmanager
    def _structure(self, structure_id: str) -> Generator[sqlite3.Connection]:
        self._require_structure(structure_id)
        conn = self.store.open(structure_id)
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _sides(
        self, source_id: str | None, target_id: str | None
    ) -> Generator[tuple[sqlite3.Connection | None, sqlite3.Connection | None]]:
        opened: list[sqlite3.Connection] = []
        try:
            source = self._open_optional(source_id, opened)
            target = self._open_optional(target_id, opened)
            yield source, target
        finally:
            for conn in opened:
                conn.close()

    def _open_optional(
        self, structure_id: str | None, opened: list[sqlite3.Connection]
    ) -> sqlite3.Connection | None:
        if not structure_id:
            return None
        self._require_structure(structure_id)
        conn = self.store.open(structure_id)
        opened.append(conn)
        return conn

    def _read_path(self, path: str) -> Path:
        local = self._local(path)
        if local is None:
            raise Kd2Error(
                f"Путь «{path}» серверу не виден: папка не подключена (projects.local.yaml → "
                "scripts/setup_local.py)"
            )
        if not local.exists():
            # Внутренний путь контейнера агенту не показываем: остаётся путь, который он передал.
            if self._inside_connected(local):
                raise Kd2Error(f"Файл не найден: «{path}»")
            raise Kd2Error(
                f"Путь «{path}» не найден: путь не входит в подключённые папки проектов "
                "(`project_list`)"
            )
        return local

    def _write_path(self, path: str) -> Path:
        if not _is_absolute(path):
            return Path(path)
        local = self._local(path)
        if local is None:
            raise WorkspacePathError(
                f"Сохранение «{path}» отклонено: путь вне рабочей папки и папок правил проектов. "
                f"Разрешено: {', '.join(self.writable_dirs())}"
            )
        return local

    def _writable(self, path: str) -> Path:
        """Путь записи на сервере — в рабочей папке или `rules_dir` проекта; иначе ошибка с
        разрешёнными каталогами путями агента (пути контейнера агенту ничего не скажут)."""
        try:
            local = self.workspace.resolve(self._write_path(path), list(self.rules_dirs().values()))
        except WorkspacePathError as error:
            raise WorkspacePathError(
                f"Сохранение «{path}» отклонено: путь вне рабочей папки и папок правил проектов. "
                f"Разрешено: {', '.join(self.writable_dirs())}"
            ) from error
        folder = self.workspace.service_folder(local)
        if folder is not None:
            raise WorkspacePathError(
                f"Сохранение «{path}» отклонено: {folder} — служебная папка сервера. "
                "Выберите другой путь в рабочей папке"
            )
        return local

    def _local(self, path: str) -> Path | None:
        r"""Локальный путь сервера; абсолютный путь агента, который не удалось перевести на этой ОС
        (например, `C:\…` в Linux-контейнере вне подключённых папок), — `None`."""
        if not _is_absolute(path):
            path = normalize_relative(path)
        local = self.settings.path_map.to_local(path)
        if _is_absolute(path) and not local.is_absolute():
            return None
        return local

    def _host(self, path: Path) -> str:
        return self.settings.path_map.to_host(path.resolve())

    def _host_text(self, path: str) -> str:
        # Сырая строка, без Path(): контейнерный `/projects/…` на Windows иначе
        # перестаёт совпадать с картой путей.
        return self.settings.path_map.to_host(path) if path else ""

    def _inside_connected(self, path: Path) -> bool:
        """Путь лежит в рабочей папке, папке проекта или папке живых правил."""
        resolved = path.resolve()
        roots = [
            self.workspace.root,
            *self.settings.project_dirs.values(),
            *self.rules_dirs().values(),
        ]
        for root in roots:
            try:
                resolved.relative_to(root.resolve())
            except ValueError:
                continue
            return True
        return False

    def _project_view(self, project: RulesProject) -> dict[str, Any]:
        document = project.document
        if isinstance(document, RegistrationRules):
            kind = "registration"
        elif isinstance(document, ExchangeRules):
            kind = "exchange"
        else:
            kind = project.kind
        view: dict[str, Any] = {
            "project_id": project.id,
            "kind": kind,
            "source_path": self._host(project.source_path) if project.source_path else None,
            "saved_path": self._host(project.saved_path) if project.saved_path else None,
            "modified": project.modified,
        }
        if document is None:
            return view
        view["counts"] = counts(document)
        if isinstance(document, ExchangeRules):
            view["name"] = str(document.root.values.get("Наименование", ""))
            view["source"] = document.source_name
            view["target"] = document.target_name
        elif isinstance(document, RegistrationRules):
            view["name"] = str(document.root.values.get("Наименование", ""))
            view["exchange_plan"] = document.exchange_plan
        return view

    def _load_view(self, result: LoadResult) -> dict[str, Any]:
        view: dict[str, Any] = {
            "structure_id": result.structure_id,
            "reused": result.reused,
            "counts": result.counts,
            "elapsed_s": result.elapsed_s,
            "message": result.message,
        }
        if result.unresolved:
            top = sorted(result.unresolved.items(), key=lambda item: -item[1])[:20]
            view["unresolved_total"] = len(result.unresolved)
            view["unresolved_top"] = dict(top)
        handlers = HandlerModules.load(self.store.meta(result.structure_id))
        if handlers is not None and handlers.mode != ABSENT:
            view["kd2_handlers"] = _handlers_view(handlers)
        return view
