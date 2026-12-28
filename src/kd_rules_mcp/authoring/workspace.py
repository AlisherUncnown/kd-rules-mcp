"""Рабочий проект правил: открытие XML, пустые правила для пары структур, запись в рабочую папку.

Писатель заголовка — `reference/kd2-cfg/DataProcessors/ВыгрузкаКонвертации/Ext/ObjectModule.bsl`
(`ВыгрузитьРеквизитыКонвертации`, `ВыгрузитьКонвертацию`). Ниже строки этого файла обозначены `ВК:`.

Снимки проектов лежат в `<корень>/.projects/<id>/` и восстанавливаются при создании рабочей папки:
`meta.json` читается сразу, `rules.xml` — при первом `get`.

Проект помнит SHA-256 каждого файла, который открыл или сохранил (`known_versions`). Файл с другим
содержимым `save` не заменяет без подтверждения; прежняя версия файла рабочей папки уходит в
`.history` (`authoring/history.py`).
"""

import base64
import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import BinaryIO

from kd_rules_mcp.authoring.history import (
    HISTORY_DIR,
    prune_versions,
    store_version,
    version_folder,
)
from kd_rules_mcp.errors import (
    DuplicateProjectError,
    FileChangedError,
    Kd2Error,
    ProjectNotFoundError,
    RulesFormatError,
    WorkspacePathError,
)
from kd_rules_mcp.kd2.model import ExchangeRules, Node, RegistrationRules, RulesDocument
from kd_rules_mcp.kd2.rules_io import SUPPORTED_FORMAT_VERSION, dump_rules, load_rules
from kd_rules_mcp.kd2.xmlstyle import KD_STYLE, preserve_line_endings
from kd_rules_mcp.links import linked_part
from kd_rules_mcp.structures.store import StructureStore
from kd_rules_mcp.validation.handlers import HandlerExport, HandlerFile

logger = logging.getLogger("kd_rules_mcp")

# Каталог снимков внутри рабочей папки. Имя проекта — один компонент пути из `_ID_PART`.
_PROJECTS_DIR = ".projects"
# Папки рабочей папки, куда пишет только сам сервер.
_SERVICE_DIRS = frozenset({_PROJECTS_DIR, HISTORY_DIR})
_META_VERSION = 1
# Идентификатор каталога снимка и аргумент инструментов: латиница, чтобы клиенты MCP
# не искажали его. Кириллица в имени файла сюда не попадает — см. `open_rules`.
_ID_PART = re.compile(r"^[A-Za-z0-9_.-]+$")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# Файл проекту известен, а его содержимое — нет: не совпадает ни с каким хешем.
_UNKNOWN_VERSION = ""
# Длины префикса SHA-256 при коллизии идентификатора файла (design Р1).
_HASH_LENGTHS = (4, 6, 8)

# Значение заполнения Конвертации.РежимСовместимости
# (reference/kd2-cfg/Catalogs/Конвертации.xml:1404); имя значения пишет ВК:422.
_COMPATIBILITY = "РежимСовместимостиСБСП20"

# Код справочника — строка фиксированной длины 40
# (reference/kd2-cfg/Catalogs/Конвертации.xml:43, :46).
_CODE_LENGTH = 40


@dataclass(eq=False, slots=True)
class RulesProject:
    """Открытый рабочий проект: документ в памяти, пути и признак несохранённых правок.

    `modified` — документ менялся после открытия, создания или последнего сохранения.
    Новый проект, который ещё ни разу не писали, виден по `saved_path is None`.
    `document` равен `None`, пока снимок не разобран (`get`).
    `normalized_path` — ключ исходного файла (`identity_path`); `source_mtime_ns` и
    `source_size` — его время и размер на момент открытия. По ним узнаётся файл снимка, который
    записал сервер без `known_versions`; изменился ли файл, решает содержимое.
    `known_versions` — ключ пути → SHA-256 (hex) файла, каким проект его открыл или сохранил.
    Пустая строка — файл проекту известен, а его содержимое нет.
    `handlers` — карта строк последнего `handlers_export`.
    `private` — копия по запросу: свой документ того же файла, путь общего проекта не занимает.
    `validation_inputs` — тройка последнего успешного `rules_validate`
    (`source_structure`, `target_structure`, `exchange_project_id`). В `meta.json` — только
    эти идентификаторы, сами структуры в снимок не попадают; старый снимок без поля — `None`.
    """

    id: str
    document: RulesDocument | None
    source_path: Path | None
    saved_path: Path | None = None
    modified: bool = False
    kind: str = "exchange"
    normalized_path: str | None = None
    source_mtime_ns: int | None = None
    source_size: int | None = None
    handlers: HandlerExport | None = None
    private: bool = False
    validation_inputs: tuple[str | None, str | None, str | None] | None = None
    # Свидетельство последнего сохранения; старый снимок без хеша не связывает файл с проектом.
    saved_sha256: str | None = None
    saved_structures: dict[str, dict[str, str]] = field(default_factory=dict)
    known_versions: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SavedRules:
    """Результат `save`: файл, копия прежней версии и хеш замены, которой проект не видел.

    `history` — `None`, если заменять было нечего, содержимое то же или файл лежит в `rules_dir`.
    `unseen_sha256` — SHA-256 заменённого файла, который проект не открывал и не сохранял;
    байты были те же — `None`: замены не было.
    `snapshot_saved` — ложь, если файл записан, а снимок проекта — нет.
    """

    path: Path
    history: Path | None = None
    unseen_sha256: str | None = None
    snapshot_saved: bool = True


@dataclass(frozen=True, slots=True)
class OpenedProject:
    """Результат `open_rules`: проект и признаки повторного открытия.

    `reused` — тот же нормализованный путь уже открыт, документ с диска не читался.
    У приватной копии всегда ложь: файл читается заново.
    `source_changed` — содержимое файла не то, что проект последним открыл или сохранил по этому
    пути; смотреть вместе с `reused`. У приватной копии всегда ложь.
    """

    project: RulesProject
    reused: bool
    source_changed: bool


class RulesWorkspace:
    """Рабочая папка правил (design.md, Д5): проекты в памяти и снимки в `.projects`.

    Запись правил — только внутрь корня (или явно разрешённых папок). Снимок пишется
    после открытия, создания, правки, сохранения и экспорта обработчиков.
    """

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._projects: dict[str, RulesProject] = {}
        # Нормализованный путь исходного файла → идентификатор общего проекта.
        # Приватные копии тот же путь не занимают.
        self._by_source: dict[str, str] = {}
        self._restore()

    def open_rules(self, path: Path | str, *, private: bool = False) -> OpenedProject:
        """Открывает правила обмена или регистрации из XML по любому читаемому пути.

        Идентификатор — `<stem>-<hash>`: `stem` — имя файла без расширения, если оно
        целиком из `[A-Za-z0-9_.-]`, иначе латинский префикс вида правил (`exchange` или
        `registration`). Кириллицу в идентификатор не кладём: клиенты MCP искажают такие
        аргументы. `hash` — первые 4 шестнадцатеричных знака SHA-256 нормализованного
        пути сервера (`identity_path`); если идентификатор уже занят другим путём —
        6, затем 8 знаков. Повтор того же пути возвращает тот же проект, файл не
        перечитывается.

        `private=True` всегда читает файл заново и создаёт новый проект
        `<обычный идентификатор>-p<N>`: `N` — первое свободное число с 1, с учётом
        уже открытых и восстановленных проектов. Копия не занимает путь, поэтому
        открытие без флага её не находит и не переиспользует.
        """
        source = Path(path)
        source_key = identity_path(source)
        if not private:
            existing_id = self._by_source.get(source_key)
            if existing_id is not None:
                project = self.get(existing_id)
                return OpenedProject(project, True, _source_changed(project, source))
        # Хеш — по тем же байтам, из которых разобран документ. Время и размер — до чтения:
        # запись между ними даст лишний отказ после отката сервера, а не пропуск.
        mtime_ns, size = _source_stat(source)
        data = source.read_bytes()
        document = load_rules(data)
        kind = _document_kind(document)
        project_id = self._file_id(_file_stem(source, kind), source_key)
        if private:
            project_id = self._private_id(project_id)
        project = self._remember(
            document,
            source.resolve(),
            project_id,
            kind=kind,
            normalized_path=source_key,
            source_mtime_ns=mtime_ns,
            source_size=size,
            private=private,
            known_versions={source_key: _sha256(data)},
        )
        return OpenedProject(project, False, False)

    def create_exchange(
        self,
        store: StructureStore,
        source_id: str,
        target_id: str,
        project_id: str | None = None,
    ) -> RulesProject:
        """Пустые правила обмена для пары структур.

        Без `project_id` идентификатор — `new-<источник>-<приёмник>`; занятый получает
        суффикс `-2`, `-3`. Явный занятый — `DuplicateProjectError`.
        Неизвестный идентификатор структуры — `StructureNotFoundError` из кэша, проект не создаётся.
        """
        source = store.meta(source_id)
        target = store.meta(target_id)
        chosen = self._explicit_or_derived(
            project_id, f"new-{_safe_token(source_id)}-{_safe_token(target_id)}"
        )
        return self._remember(_empty_exchange(source, target), None, chosen, kind="exchange")

    def get(self, project_id: str) -> RulesProject:
        """Рабочий проект по идентификатору; при первом обращении разбирает снимок.

        Нет такого — ошибка со списком открытых. Битый снимок — `RulesFormatError`
        с путём снимка и `source_path`, остальные проекты не затрагиваются.
        """
        project = self._lookup(project_id)
        if project.document is None:
            self._load_snapshot(project)
        return project

    def iter_projects(self) -> Iterator[RulesProject]:
        """Проекты для списка. Снимок разбирается; битый остаётся без документа.

        Ошибка разбора пишется в лог и не мешает остальным проектам.
        """
        for project_id in self.ids():
            try:
                yield self.get(project_id)
            except RulesFormatError as error:
                logger.warning("%s", error)
                yield self._lookup(project_id)

    def projects_by_file(self) -> dict[str, list[str]]:
        """Ключ пути (`path_key`) → проекты, которые этот файл открыли или сохранили.

        Только по сведениям о проектах: снимки не разбираются, к диску обращений нет.
        """
        found: dict[str, list[str]] = {}
        for project in self._projects.values():
            keys = set(project.known_versions)
            if project.normalized_path is not None:
                keys.add(project.normalized_path)
            if project.saved_path is not None:
                keys.add(path_key(project.saved_path))
            for key in keys:
                found.setdefault(key, []).append(project.id)
        return found

    def check_destination(
        self,
        path: Path | str,
        *,
        overwrite: bool = False,
        allowed: Sequence[Path] = (),
    ) -> Path:
        """Проверяет путь записи и запрет перезаписи. Каталог и файл не создаёт.

        После `resolve` (включая `..` и симлинки) путь должен лежать внутри корня или одной
        из `allowed`, но не в `.projects` и не в `.history`, иначе `WorkspacePathError`.
        Существующий файл — только при `overwrite=True`.
        """
        destination = self._destination(path, allowed)
        folder = self.service_folder(destination)
        if folder is not None:
            raise WorkspacePathError(
                f"Сохранение отклонено: {folder} — служебная папка сервера. "
                "Выберите другой путь в рабочей папке"
            )
        if destination.is_dir():
            raise Kd2Error("По этому пути лежит папка, а не файл: выберите другое имя")
        if destination.is_file() and not overwrite:
            raise _already_exists(destination)
        return destination

    def service_folder(self, path: Path) -> str | None:
        """Служебная папка (`.projects`, `.history`), в которой лежит путь после `resolve`.

        Регистр не важен на любой ОС: в контейнере рабочая папка подключена с Windows, и
        `.History` — та же папка. Точку и пробел в конце имени Windows отбрасывает, часть после
        `:` — поток той же папки. Короткое имя (`HISTOR~1`) узнаётся по самой папке.
        """
        try:
            parts = path.relative_to(self.root.resolve()).parts
        except ValueError:
            return None
        if not parts:
            return None
        name = parts[0].partition(":")[0].rstrip(". ").casefold()
        if name in _SERVICE_DIRS:
            return name
        top = self.root / parts[0]
        return next(
            (item for item in _SERVICE_DIRS if _same_file(str(self.root / item), top)), None
        )

    def check_version(
        self, project_id: str, destination: Path, expected_sha256: str | None = None
    ) -> bytes | None:
        """Можно ли заменить файл `destination`: байты с диска, `None` — файла нет.

        `destination` — из `check_destination`. С `expected_sha256` на диске должна быть ровно эта
        версия, без него — та, которую проект открыл или сохранил; иначе `FileChangedError`.
        Файл, который проект не видел, заменить можно.
        """
        return self._current(self.get(project_id), destination, parse_sha256(expected_sha256))

    def save(
        self,
        project_id: str,
        path: Path | str,
        *,
        overwrite: bool = False,
        allowed: Sequence[Path] = (),
        saved_structures: dict[str, dict[str, str]] | None = None,
        expected_sha256: str | None = None,
        must_be_new: bool = False,
    ) -> SavedRules:
        """Пишет XML проекта внутрь рабочей папки (или разрешённой папки) и запоминает путь.

        Путь относительный к корню или абсолютный. Проверку пути и `overwrite` делает
        `check_destination`, проверку содержимого — `check_version`. Прежний файл рабочей папки
        сначала копируется в `.history`; копия не записалась — файл не заменяется.
        `must_be_new` — при первой проверке файла не было: появился с тех пор — отказ.
        Успешная запись сбрасывает `modified` и обновляет снимок. Те же байты не переписываются.
        Файл сохранения снимок не заменяет: каталог `.projects` живёт отдельно.
        """
        expected = parse_sha256(expected_sha256)
        project = self.get(project_id)
        document = project.document
        if document is None:
            raise RulesFormatError(f"Проект «{project_id}» не загружен из снимка")
        destination = self.check_destination(path, overwrite=overwrite, allowed=allowed)
        # Сначала байты: отказ писателя не создаёт каталог и не трогает прежний файл.
        data = dump_rules(document)
        current = self._current(project, destination, expected)
        unseen = None
        if current is not None:
            if not overwrite:
                # Файл появился уже после `check_destination`.
                raise _already_exists(destination)
            if must_be_new:
                raise _changed_on_disk(destination)
            data = preserve_line_endings(current, data)
            if current != data and not _known_keys(project, destination):
                unseen = _sha256(current)
        history = None
        if current is not None and current != data:
            self._refuse_history_link(destination)
            history = self._store_history(destination, current, allowed)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # Построчная сверка концов строк и копия большого файла идут секунды: за это время файл
        # мог измениться или появиться. Поэтому последняя проверка — прямо перед записью.
        if _read_file(destination) != current:
            raise _changed_on_disk(destination)
        if data != current:
            self._write(destination, data, current, history)
        if history is not None:
            prune_versions(history.parent)
        digest = _sha256(data)
        for key in {identity_path(destination), *_known_keys(project, destination)}:
            project.known_versions[key] = digest
        project.saved_path = destination
        project.saved_sha256 = base64.b64encode(bytes.fromhex(digest)).decode("ascii")
        if saved_structures is not None:
            project.saved_structures = saved_structures
        project.modified = False
        try:
            self.snapshot(project_id)
        except OSError:
            # Файл уже записан: отказ скрыл бы замену и путь прежней версии.
            logger.exception("Снимок проекта %s после сохранения не записан", project_id)
            return SavedRules(destination, history, unseen, snapshot_saved=False)
        return SavedRules(destination, history, unseen)

    def _write(
        self, destination: Path, data: bytes, current: bytes | None, history: Path | None
    ) -> None:
        """Пишет файл; сбой посреди записи (кончился диск) возвращает прежнее содержимое.

        Новый файл создаётся исключительно: появился чужой — `FileChangedError`, он не тронут.
        Сбой открытия ничего не меняет. После сбоя записи откат идёт по имени файла: если в этот миг
        файл подменила другая программа, он затронет и его (design, Non-Goals).
        """
        try:
            handle = destination.open("xb" if current is None else "wb")
        except FileExistsError as error:
            raise _changed_on_disk(destination) from error
        except OSError as error:
            raise Kd2Error(
                f"Файл не записан ({error.strerror or error}): открыть его для записи не удалось"
            ) from error
        try:
            with handle:
                _put(handle, data)
        except OSError as error:
            reason = error.strerror or str(error)
            if self._undo(destination, current):
                raise Kd2Error(
                    f"Файл не записан ({reason}), "
                    + ("новый файл убран" if current is None else "прежнее содержимое возвращено")
                ) from error
            kept = (
                "копии нет"
                if history is None
                else f"прежняя версия — {history.relative_to(self.root.resolve()).as_posix()}"
            )
            raise Kd2Error(
                f"Файл записан не полностью ({reason}), вернуть прежнее состояние не удалось: "
                f"{kept}"
            ) from error

    def _undo(self, destination: Path, current: bytes | None) -> bool:
        """Прежнее состояние после оборванной записи; ложь — на диске не оно."""
        try:
            if current is None:
                destination.unlink()
            else:
                with destination.open("wb") as handle:
                    _put(handle, current)
            return _read_file(destination) == current
        except OSError:
            return False

    def _refuse_history_link(self, destination: Path) -> None:
        """Файл — жёсткая ссылка на прежнюю версию: запись в него испортила бы копию."""
        try:
            links = destination.stat().st_nlink
        except FileNotFoundError as error:
            # Файл удалили, пока сверялись концы строк.
            raise _changed_on_disk(destination) from error
        if links < 2:
            return
        versions = (self.root / HISTORY_DIR).rglob("*.xml")
        if any(_same_file(str(version), destination) for version in versions):
            raise Kd2Error(
                f"Файл не заменён: он — жёсткая ссылка на прежнюю версию в {HISTORY_DIR}, запись "
                "испортила бы её. Замените файл обычной копией и повторите"
            )

    def _current(
        self, project: RulesProject, destination: Path, expected: str | None
    ) -> bytes | None:
        """Байты файла на диске, если их разрешено заменить (`check_version`)."""
        current = _read_file(destination)
        if current is None:
            if expected is not None:
                raise file_changed(str(destination), None, None)
            return None
        digest = _sha256(current)
        if expected is None:
            keys = _known_keys(project, destination)
            if keys and project.known_versions[keys[0]] != digest:
                raise _changed_on_disk(destination)
        elif expected != digest:
            raise _changed_on_disk(destination)
        return current

    def _store_history(
        self, destination: Path, data: bytes, allowed: Sequence[Path]
    ) -> Path | None:
        """Копия прежней версии в `.history`. Файлы `rules_dir` не копируются: их хранит git.

        Рабочая папка внутри `rules_dir` или равна ей — её файлы копируются.
        """
        root = self.root.resolve()
        live = [Path(folder).resolve() for folder in allowed]
        if not _is_inside(destination, root) or any(
            _is_inside(folder, root) and _is_inside(destination, folder) for folder in live
        ):
            return None
        folder = version_folder(root, destination)
        _check_history_folder(root, folder)
        try:
            return store_version(folder, data)
        except OSError as error:
            raise Kd2Error(
                f"Прежняя версия файла не сохранена в {HISTORY_DIR} "
                f"({error.strerror or error}), поэтому файл не заменён"
            ) from error

    def ids(self) -> list[str]:
        """Идентификаторы открытых проектов в порядке открытия (после старта — по имени снимка)."""
        return list(self._projects)

    def add(
        self, document: RulesDocument, project_id: str | None = None, *, label: str
    ) -> RulesProject:
        """Новый проект из документа, собранного сервером (правила регистрации, черновик).

        `label` — основа идентификатора (`reg-<план>`, `corr-<проект>`), если `project_id` пуст.
        Символы вне `[A-Za-z0-9_.-]` в основе заменяются коротким хешем.
        """
        chosen = self._explicit_or_derived(project_id, _safe_label(label))
        return self._remember(document, None, chosen, kind=_document_kind(document))

    def mark_modified(self, project_id: str) -> None:
        """Помечает проект изменённым и записывает снимок.

        Вызывается только после успешной правки: отказ с откатом сюда не доходит.
        """
        self.get(project_id).modified = True
        self.snapshot(project_id)

    def remember_handlers(self, project_id: str, export: HandlerExport) -> None:
        """Запоминает карту строк выгрузки обработчиков и записывает её в снимок."""
        project = self.get(project_id)
        project.handlers = export
        self.snapshot(project_id)

    def remember_validation(
        self, project_id: str, inputs: tuple[str | None, str | None, str | None]
    ) -> None:
        """Запоминает тройку структур последнего `rules_validate` и пишет её в снимок.

        Та же тройка — ничего не пишется. Иначе переписывается только `meta.json`, если
        `rules.xml` снимка уже есть: перезаписывать правила ради трёх идентификаторов незачем.
        """
        project = self.get(project_id)
        if project.validation_inputs == inputs:
            return
        project.validation_inputs = inputs
        directory = self._snapshot_dir(project.id)
        if (directory / "rules.xml").is_file():
            _atomic_write(directory / "meta.json", _dump_meta(project))
        else:
            self.snapshot(project_id)

    def snapshot(self, project_id: str) -> None:
        """Пишет `rules.xml`, `handlers.json` (если карта есть) и `meta.json` атомарно.

        `meta.json` — последним: обрыв записи не подменяет сведения о проекте новыми
        при старых правилах. Пути в снимке — серверные.
        """
        project = self._lookup(project_id)
        document = project.document
        if document is None:
            raise RulesFormatError(f"Проект «{project_id}» не загружен, снимок не записан")
        data = dump_rules(document)
        directory = self._snapshot_dir(project.id)
        directory.mkdir(parents=True, exist_ok=True)
        _atomic_write(directory / "rules.xml", data)
        if project.handlers is not None:
            _atomic_write(directory / "handlers.json", _dump_handlers(project.handlers))
        _atomic_write(directory / "meta.json", _dump_meta(project))

    def close(self, project_id: str) -> bool:
        """Удаляет проект из памяти и каталог снимка. Файлы `save` не трогает.

        Возвращает, был ли каталог снимка на диске.
        """
        project = self._lookup(project_id)
        self._projects.pop(project.id)
        # Путь снимается только у проекта, который его занимает. Приватная копия
        # в `_by_source` не входит, поэтому её закрытие общий проект не забывает.
        if (
            project.normalized_path is not None
            and self._by_source.get(project.normalized_path) == project.id
        ):
            self._by_source.pop(project.normalized_path)
        directory = self._snapshot_dir(project.id)
        existed = directory.is_dir()
        if existed:
            shutil.rmtree(directory)
        return existed

    def resolve(self, path: Path | str, allowed: Sequence[Path] = ()) -> Path:
        """Проверенный путь внутри рабочей папки или `allowed`; вне их — `WorkspacePathError`."""
        return self._destination(path, allowed)

    def _remember(
        self,
        document: RulesDocument,
        source_path: Path | None,
        project_id: str,
        *,
        kind: str,
        normalized_path: str | None = None,
        source_mtime_ns: int | None = None,
        source_size: int | None = None,
        private: bool = False,
        known_versions: dict[str, str] | None = None,
    ) -> RulesProject:
        project = RulesProject(
            project_id,
            document,
            source_path,
            kind=kind,
            normalized_path=normalized_path,
            source_mtime_ns=source_mtime_ns,
            source_size=source_size,
            private=private,
            known_versions=known_versions or {},
        )
        self._projects[project.id] = project
        try:
            self.snapshot(project.id)
        except Exception:
            # Без снимка проект не переживёт перезапуск: не оставляем его и в списке.
            self._projects.pop(project.id)
            raise
        if normalized_path is not None and not private:
            self._by_source[normalized_path] = project.id
        return project

    def _lookup(self, project_id: str) -> RulesProject:
        project = self._projects.get(project_id)
        if project is not None:
            return project
        raise ProjectNotFoundError(
            f"Рабочего проекта «{project_id}» нет ({_known(self._projects)})"
        )

    def _explicit_or_derived(self, project_id: str | None, derived: str) -> str:
        if project_id:
            return self._claim(project_id)
        if derived not in self._projects:
            return derived
        number = 2
        while f"{derived}-{number}" in self._projects:
            number += 1
        return f"{derived}-{number}"

    def _claim(self, project_id: str) -> str:
        if not _valid_id(project_id):
            raise Kd2Error(
                "Идентификатор проекта правил может содержать только латинские буквы, "
                "цифры, точку, подчёркивание и дефис"
            )
        if project_id in self._projects:
            raise DuplicateProjectError(
                f"Идентификатор «{project_id}» уже занят ({_known(self._projects)})"
            )
        return project_id

    def _file_id(self, stem: str, source_key: str) -> str:
        digest = path_digest(source_key)
        for length in _HASH_LENGTHS:
            candidate = f"{stem}-{digest[:length]}"
            other = self._projects.get(candidate)
            if other is None or other.normalized_path == source_key:
                return candidate
        candidate = f"{stem}-{digest}"
        if candidate not in self._projects:
            return candidate
        number = 2
        while f"{candidate}-{number}" in self._projects:
            number += 1
        return f"{candidate}-{number}"

    def _private_id(self, base: str) -> str:
        """Первый свободный идентификатор копии `<base>-p<N>`, `N` с 1."""
        number = 1
        while f"{base}-p{number}" in self._projects:
            number += 1
        return f"{base}-p{number}"

    def _snapshot_dir(self, project_id: str) -> Path:
        return self.root / _PROJECTS_DIR / project_id

    def _load_snapshot(self, project: RulesProject) -> None:
        directory = self._snapshot_dir(project.id)
        rules_path = directory / "rules.xml"
        try:
            document = load_rules(rules_path)
        except (OSError, RulesFormatError) as error:
            raise _snapshot_error(project, rules_path, error) from error
        handlers: HandlerExport | None = None
        handlers_path = directory / "handlers.json"
        if handlers_path.is_file():
            try:
                handlers = _load_handlers(handlers_path)
            except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
                raise _snapshot_error(project, handlers_path, error) from error
        project.document = document
        project.kind = _document_kind(document)
        project.handlers = handlers

    def _restore(self) -> None:
        base = self.root / _PROJECTS_DIR
        if not base.is_dir():
            return
        for directory in sorted(path for path in base.iterdir() if path.is_dir()):
            self._restore_one(directory)

    def _restore_one(self, directory: Path) -> None:
        if not _valid_id(directory.name):
            logger.warning(
                "Снимок %s пропущен: имя каталога не является идентификатором проекта", directory
            )
            return
        meta_path = directory / "meta.json"
        if not meta_path.is_file():
            logger.warning("Снимок %s пропущен: нет meta.json", directory)
            return
        try:
            payload = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as error:
            logger.warning("Снимок %s пропущен: meta.json не читается (%s)", directory, error)
            return
        if not isinstance(payload, dict) or payload.get("version") != _META_VERSION:
            version = payload.get("version") if isinstance(payload, dict) else None
            logger.warning("Снимок %s пропущен: версия %s", directory, version)
            return
        if payload.get("id") != directory.name:
            logger.warning("Снимок %s пропущен: id в meta.json не совпадает с каталогом", directory)
            return
        kind = payload.get("kind")
        if kind not in ("exchange", "registration"):
            logger.warning("Снимок %s пропущен: неизвестный вид %s", directory, kind)
            return
        source_path = _meta_path(payload.get("source_path"))
        normalized = identity_path(source_path) if source_path is not None else None
        private = payload.get("private") is True
        project = RulesProject(
            directory.name,
            None,
            source_path,
            saved_path=_meta_path(payload.get("saved_path")),
            modified=bool(payload.get("modified", False)),
            kind=kind,
            normalized_path=normalized,
            source_mtime_ns=_meta_int(payload.get("source_mtime_ns")),
            source_size=_meta_int(payload.get("source_size")),
            private=private,
            validation_inputs=_meta_inputs(payload.get("validation_inputs"), directory),
            saved_sha256=(
                payload["saved_sha256"] if isinstance(payload.get("saved_sha256"), str) else None
            ),
            saved_structures=_meta_structures(payload.get("saved_structures")),
        )
        project.known_versions = (
            _meta_versions(payload["known_versions"], project, directory)
            if "known_versions" in payload
            else _legacy_versions(project)
        )
        self._projects[project.id] = project
        # Копия делит путь с общим проектом и не должна подменять его в `_by_source`.
        if normalized is None or private:
            return
        previous = self._by_source.get(normalized)
        if previous is not None and previous != project.id:
            logger.warning("Снимок %s: путь %s уже у проекта %s", directory, normalized, previous)
        self._by_source[normalized] = project.id

    def _destination(self, path: Path | str, allowed: Sequence[Path] = ()) -> Path:
        roots = [self.root.resolve(), *(Path(folder).resolve() for folder in allowed)]
        candidate = Path(normalize_relative(os.fspath(path)))
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if not any(_is_inside(resolved, root) for root in roots):
            raise WorkspacePathError(
                f"Сохранение «{resolved}» отклонено: путь вне рабочей папки"
                f"{' и папок правил проектов' if allowed else ''}. "
                f"Разрешено: {', '.join(str(root) for root in roots)}"
            )
        return resolved


def identity_path(path: Path) -> str:
    """Нормализованный путь сервера: `resolve()`, `os.path.normcase`, разделители `/`.

    Один и тот же файл (другой регистр, другой вид косой черты, симлинк) даёт одну строку.
    По ней считается хеш идентификатора и ищется уже открытый проект.
    """
    return path_key(path.resolve())


def path_digest(path_key: str) -> str:
    """SHA-256 нормализованного пути, шестнадцатеричная строка.

    Отдельная функция: тест подменяет её, чтобы проверить удлинение хеша при коллизии.
    """
    return hashlib.sha256(path_key.encode("utf-8")).hexdigest()


def normalize_relative(path: str) -> str:
    """Обратная косая в относительном пути — разделитель каталогов, не символ имени.

    Абсолютный путь Windows (`C:\\…`, `\\\\сервер\\…`) и POSIX (`/…`) не меняется:
    его переводит соответствие путей агента и сервера.
    """
    if PureWindowsPath(path).is_absolute() or PurePosixPath(path).is_absolute():
        return path
    return path.replace("\\", "/")


def _valid_id(value: str) -> bool:
    """Идентификатор — один компонент пути, без `.` и `..`."""
    return _ID_PART.fullmatch(value) is not None and value not in {".", ".."}


def _file_stem(path: Path, kind: str) -> str:
    """Имя файла без расширения либо латинский префикс вида правил.

    Кириллица и прочие символы в идентификатор не входят: клиенты MCP искажают такие
    аргументы. Тогда префикс — `exchange` или `registration`.
    """
    stem = path.stem
    if _valid_id(stem):
        return stem
    return kind


def _safe_token(value: str) -> str:
    """Фрагмент идентификатора: как есть, если он из допустимых символов, иначе 4 знака хеша."""
    if _valid_id(value):
        return value
    return path_digest(value)[:4]


def _safe_label(label: str) -> str:
    """Основа идентификатора без файла. Недопустимые символы заменяются хешем хвоста."""
    if _valid_id(label):
        return label
    prefix, separator, _rest = label.partition("-")
    head = prefix if separator and _valid_id(prefix) else "project"
    return f"{head}-{path_digest(label)[:4]}"


def _document_kind(document: RulesDocument) -> str:
    return "registration" if isinstance(document, RegistrationRules) else "exchange"


def _known(projects: dict[str, RulesProject]) -> str:
    return ", ".join(projects) or "нет открытых проектов"


def _source_stat(path: Path) -> tuple[int, int]:
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


def _source_changed(project: RulesProject, source: Path) -> bool:
    try:
        data = source.read_bytes()
    except OSError:
        return True
    return content_changed(project, source, data)


def content_changed(project: RulesProject, path: Path, data: bytes) -> bool:
    """Байты файла — не та версия, которую проект последней открыл или сохранил по этому пути."""
    keys = _known_keys(project, path)
    return not keys or project.known_versions[keys[0]] != _sha256(data)


def parse_sha256(value: str | None) -> str | None:
    """Хеш из аргумента инструмента: регистр и пробелы по краям не важны, пустой — не задан."""
    text = (value or "").strip().lower()
    if not text:
        return None
    if _SHA256.fullmatch(text) is None:
        raise ValueError(
            "expected_sha256: нужен SHA-256 файла — 64 шестнадцатеричных знака "
            "из ответа file_changed"
        )
    return text


def file_changed(path: str, sha256: str | None, modified_at: str | None) -> FileChangedError:
    """Отказ `file_changed`. `path` — как показать; `sha256` пуст, если файла нет."""
    details = {"path": path, "sha256": sha256, "modified_at": modified_at}
    if sha256 is None:
        return FileChangedError(
            f"Файла «{path}» уже нет: его удалили или переименовали. Правила не записаны. "
            "Проверьте, нужен ли файл; чтобы создать его заново, повторите без expected_sha256",
            details,
        )
    return FileChangedError(
        f"Файл «{path}» на диске — не та версия, которую видел проект или назвал "
        "expected_sha256. Файл не заменён, правки проекта на месте. Сравните rules_diff (left — "
        "этот файл, right — проект, include_header=true, order=true), перенесите чужие правки в "
        "проект и повторите с expected_sha256 — SHA-256 из этого ответа",
        details,
    )


def _already_exists(path: Path) -> Kd2Error:
    return Kd2Error(f"Файл «{path}» уже существует; повторная запись только при overwrite=True")


def _changed_on_disk(path: Path) -> FileChangedError:
    """`file_changed` по тому, что лежит на диске сейчас: хеш и время одной версии."""
    data = _read_file(path)
    if data is None:
        return file_changed(str(path), None, None)
    try:
        modified = datetime.fromtimestamp(path.stat().st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except OSError:
        modified = None
    return file_changed(str(path), _sha256(data), modified)


def _check_history_folder(root: Path, folder: Path) -> None:
    """Папка версий — настоящая: по ссылке копия и чистка ушли бы в чужую папку."""
    link = linked_part(root, folder.relative_to(root))
    if link is not None:
        raise Kd2Error(
            f"Файл не заменён: {link.relative_to(root).as_posix()} — ссылка на другую "
            "папку, прежнюю версию туда не сохраняем. Уберите ссылку и повторите"
        )


def _put(handle: BinaryIO, data: bytes) -> None:
    handle.write(data)
    handle.flush()


def path_key(path: Path) -> str:
    """Ключ пути, который уже прошёл `resolve`: без обращения к диску."""
    return os.path.normcase(str(path)).replace("\\", "/")


def _known_keys(project: RulesProject, path: Path) -> list[str]:
    """Ключи `known_versions` этого файла: сначала его путь, затем другие имена того же файла.

    Другое имя — жёсткая ссылка или, в контейнере над папкой Windows, другой регистр: там
    `normcase` регистр не меняет, и `Rules.xml` с `rules.xml` дают разные ключи одного файла.
    """
    key = identity_path(path)
    return [
        *((key,) if key in project.known_versions else ()),
        *(other for other in project.known_versions if other != key and _same_file(other, path)),
    ]


def _same_file(left: str, right: Path) -> bool:
    try:
        return os.path.samefile(left, right)
    except (OSError, ValueError):
        # ValueError — ключ испорченного снимка, который путём быть не может (нулевой символ).
        return False


def _read_file(path: Path) -> bytes | None:
    """Байты файла; файла нет — `None`. Файл есть, но не читается, — исключение, а не «нет»."""
    if not path.is_file():
        return None
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _snapshot_error(project: RulesProject, path: Path, error: Exception) -> RulesFormatError:
    source = f", источник: {project.source_path}" if project.source_path else ""
    return RulesFormatError(f"Снимок «{path}» не разбирается{source}: {error}")


def _meta_path(value: object) -> Path | None:
    if not isinstance(value, str) or not value:
        return None
    return Path(value)


def _meta_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _is_utf8(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _meta_versions(value: object, project: RulesProject, directory: Path) -> dict[str, str]:
    """Карта версий из `meta.json`. Испорчена часть — остальное в силе.

    Файл, чья версия не прочитана, остаётся известным с неизвестным содержимым: проект его
    видел, поэтому замена без подтверждения отклоняется, а не проходит как «не видел».
    """
    versions: dict[str, str] = {}
    broken = not isinstance(value, dict)
    for key, version in value.items() if isinstance(value, dict) else ():
        if not _is_utf8(key):
            # Такой ключ нельзя записать обратно: каждый следующий снимок падал бы.
            broken = True
            continue
        valid = isinstance(version, str) and (
            version == _UNKNOWN_VERSION or _SHA256.fullmatch(version) is not None
        )
        broken = broken or not valid
        versions[key] = version if valid else _UNKNOWN_VERSION
    if project.normalized_path is not None and project.normalized_path not in versions:
        broken = True
        versions[project.normalized_path] = _UNKNOWN_VERSION
    if project.saved_path is not None:
        saved = identity_path(project.saved_path)
        if not versions.get(saved):
            broken = broken or saved not in versions
            versions[saved] = _saved_version(project.saved_sha256)
    if broken:
        logger.warning(
            "Снимок %s: known_versions разобран не полностью, часть версий неизвестна", directory
        )
    return versions


def _legacy_versions(project: RulesProject) -> dict[str, str]:
    """Версии файлов для снимка сервера, который содержимое не запоминал (design Р3).

    Последнее сохранение — по `saved_sha256`. Исходный файл — тот, что на диске, если время и
    размер прежние. Иначе версия неизвестна: лишний отказ снимает один повтор с хешем, а пропуск
    стоил бы чужой правки.
    """
    versions: dict[str, str] = {}
    source = project.source_path
    if source is not None and project.normalized_path is not None:
        version = _UNKNOWN_VERSION
        try:
            if _source_stat(source) == (project.source_mtime_ns, project.source_size):
                version = _sha256(source.read_bytes())
        except OSError:
            pass
        versions[project.normalized_path] = version
    if project.saved_path is not None:
        versions[identity_path(project.saved_path)] = _saved_version(project.saved_sha256)
    return versions


def _saved_version(saved_sha256: str | None) -> str:
    """`saved_sha256` (base64) в шестнадцатеричном виде; нет или не разобран — неизвестно."""
    try:
        version = base64.b64decode(saved_sha256 or "", validate=True).hex()
    except ValueError:
        return _UNKNOWN_VERSION
    return version if _SHA256.fullmatch(version) else _UNKNOWN_VERSION


_INPUT_KEYS = ("source_structure", "target_structure", "exchange_project_id")


def _meta_structures(value: object) -> dict[str, dict[str, str]]:
    """Старый снимок без происхождения структур читается с пустой картой."""
    if not isinstance(value, dict):
        return {}
    return {
        side: dict(meta)
        for side, meta in value.items()
        if side in ("source", "target")
        and isinstance(meta, dict)
        and all(isinstance(key, str) and isinstance(item, str) for key, item in meta.items())
    }


def _meta_inputs(
    value: object, directory: Path
) -> tuple[str | None, str | None, str | None] | None:
    """Тройка структур последней проверки из `meta.json`. Нет поля — `None`.

    Неверная форма не мешает восстановлению проекта: предупреждение в лог и `None`.
    Пустая строка — сторона не задана.
    """
    if value is None:
        return None
    items = [value.get(key) for key in _INPUT_KEYS] if isinstance(value, dict) else None
    if items is None or any(item is not None and not isinstance(item, str) for item in items):
        logger.warning("Снимок %s: validation_inputs не разобран, проверка без структур", directory)
        return None
    source, target, exchange = (item or None for item in items)
    return source, target, exchange


def _dump_meta(project: RulesProject) -> bytes:
    payload: dict[str, object] = {
        "version": _META_VERSION,
        "id": project.id,
        "kind": project.kind,
        "source_path": os.fspath(project.source_path) if project.source_path else None,
        "saved_path": os.fspath(project.saved_path) if project.saved_path else None,
        "saved_sha256": project.saved_sha256,
        "saved_structures": project.saved_structures,
        "known_versions": project.known_versions,
        "modified": project.modified,
    }
    if project.private:
        payload["private"] = True
    payload["source_mtime_ns"] = project.source_mtime_ns
    payload["source_size"] = project.source_size
    if project.validation_inputs is not None:
        payload["validation_inputs"] = dict(
            zip(_INPUT_KEYS, project.validation_inputs, strict=True)
        )
    payload["updated_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return _json_bytes(payload)


def _dump_handlers(export: HandlerExport) -> bytes:
    payload = {
        "files": [
            {
                "path": os.fspath(item.path),
                "address": item.address,
                "event": item.event,
                "body_start": item.body_start,
                "body_end": item.body_end,
                "line_offset": item.line_offset,
            }
            for item in export.files
        ]
    }
    return _json_bytes(payload)


def _load_handlers(path: Path) -> HandlerExport:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("handlers.json: ожидается объект")
    raw_files = payload.get("files")
    if not isinstance(raw_files, list):
        raise ValueError("handlers.json: нет списка files")
    files: list[HandlerFile] = []
    for item in raw_files:
        if not isinstance(item, dict):
            raise ValueError("handlers.json: элемент files не объект")
        files.append(
            HandlerFile(
                path=Path(str(item["path"])),
                address=str(item["address"]),
                event=str(item["event"]),
                body_start=int(item["body_start"]),
                body_end=int(item["body_end"]),
                line_offset=int(item["line_offset"]),
            )
        )
    return HandlerExport(tuple(files))


def _json_bytes(payload: object) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _atomic_write(path: Path, data: bytes) -> None:
    """Запись во временный файл того же каталога и `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
    )
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _is_inside(path: Path, root: Path) -> bool:
    """Разрешённый путь лежит внутри корня и не совпадает с самим корнем."""
    folded_path = os.path.normcase(str(path))
    folded_root = os.path.normcase(str(root))
    if folded_path == folded_root:
        return False
    try:
        Path(folded_path).relative_to(folded_root)
    except ValueError:
        return False
    return True


def _empty_exchange(source: dict[str, str], target: dict[str, str]) -> ExchangeRules:
    """Заголовок новых правил обмена без правил — как его пишет `ВыгрузитьКонвертацию`.

    Контейнеры разделов в модели не создаются: писатель всё равно открывает их пустыми
    (ВК:1457–1490 — ПКО, ПВД, ПОД, алгоритмы, запросы; ВК:517 — обработки). У новой
    конвертации включена выгрузка параметров по версии 2.01
    (`Catalogs/Конвертации/Ext/ObjectModule.bsl:22-24`), поэтому пустой контейнер
    `Параметры` тоже пишется (ВК:482–512). Сериализатор выводит эти контейнеры по
    политике ALWAYS, даже если узла в модели нет.
    """
    root = Node.new("exchange_rules", "ПравилаОбмена")
    version = Node.new("format_version", "ВерсияФормата")
    # мВерсияФормата (ВК:2602), текст тега — ВыгрузитьДанныеВерсии (ВК:420).
    version.text = SUPPORTED_FORMAT_VERSION
    version.attrs["РежимСовместимости"] = _COMPATIBILITY
    root.children["ВерсияФормата"] = version
    root.values["Ид"] = _new_code()
    root.values["Наименование"] = _conversion_name(
        source.get("config_name", ""), target.get("config_name", "")
    )
    # ДатаОбновления = ТекущаяДата() (ВК:397), в XML — XMLСтрока этой даты (ВК:405, ВК:90).
    root.values["ДатаВремяСоздания"] = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    root.children["Источник"] = _config_side("Источник", source)
    root.children["Приемник"] = _config_side("Приемник", target)
    return ExchangeRules(root, KD_STYLE)


def _new_code() -> str:
    """Новый код конвертации: GUID, дополненный пробелами до длины кода.

    `СгенерироватьУникальныйКод` — `Catalogs/Конвертации/Ext/ObjectModule.bsl:10`
    (`Строка(Новый УникальныйИдентификатор())`). Писатель выводит `Строка(Код)` (ВК:403);
    код фиксированной длины хранится с хвостовыми пробелами.
    """
    return str(uuid.uuid4()).ljust(_CODE_LENGTH)


def _conversion_name(source_name: str, target_name: str) -> str:
    """Наименование новой конвертации: «Источник --> Приемник».

    `глНаименованиеКонвертации` (`CommonModules/ОбщегоНазначения/Ext/Module.bsl:141`).
    Пустое наименование перед записью заполняется так
    (`Catalogs/Конвертации/Ext/ObjectModule.bsl:45-47`), писатель выводит его (ВК:404).
    Представление конфигурации — её наименование, а выгрузка структуры кладёт туда имя
    конфигурации (`MD83Exp/ВыгрузкаМетаданных/Ext/ObjectModule.bsl:114-115`), то есть `config_name`.
    """
    return f"{source_name.strip()} --> {target_name.strip()}".strip()


def _config_side(tag: str, meta: dict[str, str]) -> Node:
    """`Источник` или `Приемник`: имя текстом, синоним и версия из meta структуры.

    Текст — `Конфигурация.Имя` (ВК:378), атрибуты синонима и версии — ВК:380–381.
    Версии платформы в структуре нет: писатель всегда ставит атрибут (ВК:379) из
    `ПолучитьПредставлениеПриложения` (ВК:2588–2596). Значение заполнения реквизита
    `Конфигурации.Приложение` не задано (`Catalogs/Конфигурации.xml:332`), пустое
    приложение даёт пустую строку (ВК:2595).
    """
    node = Node.new("config", tag)
    node.text = meta.get("config_name", "")
    node.attrs["ВерсияПлатформы"] = ""
    node.attrs["ВерсияКонфигурации"] = meta.get("config_version", "")
    node.attrs["СинонимКонфигурации"] = meta.get("config_synonym", "")
    return node
