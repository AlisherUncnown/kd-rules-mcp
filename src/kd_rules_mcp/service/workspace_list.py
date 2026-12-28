"""Список рабочей папки: один уровень, страницами (design rules-save-guard, Р5).

Дерево не обходится: полный обход папки с тысячами файлов из контейнера занимает минуты.
Каталог даёт имена сразу, а время, размер и хеш читаются только у строк страницы.
"""

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from kd_rules_mcp.authoring.workspace import identity_path, path_key
from kd_rules_mcp.errors import FileLinkNotFoundError, WorkspacePathError
from kd_rules_mcp.service.base import ServiceBase
from kd_rules_mcp.service.file_links import _hash_file
from kd_rules_mcp.service.views import slice_rows


class _Entry(NamedTuple):
    """Запись каталога; `link` — символическая ссылка или точка подключения внутри корня."""

    name: str
    folder: bool
    link: bool


class WorkspaceListMixin(ServiceBase):
    """`workspace_list`: что лежит в рабочей папке сервера. Только чтение."""

    def workspace_list(
        self, folder: str = "", hashes: bool = False, offset: int = 0, limit: int = 50
    ) -> dict[str, Any]:
        """Папки и файлы одного уровня рабочей папки или папки внутри неё."""
        directory = self._listed_folder(folder)
        try:
            entries = self._entries(directory)
        except (FileNotFoundError, NotADirectoryError) as error:
            raise FileLinkNotFoundError(f"Папка не найдена: «{folder}»") from error
        page = slice_rows(entries, offset, limit)
        with self._lock:
            projects = self.workspace.projects_by_file()
        page["items"] = [self._row(directory, entry, hashes, projects) for entry in page["items"]]
        return {
            "workspace": self._host(self.workspace.root),
            "folder": self._shown(directory),
            **page,
        }

    def _listed_folder(self, folder: str) -> Path:
        """Папка на сервере. Граница проверяется раньше наличия: чужие имена не раскрываются."""
        root = self.workspace.root.resolve()
        if not folder.strip():
            return root
        local = self._local(folder)
        if local is None:
            raise self._outside_workspace(folder)
        try:
            resolved = (self.workspace.root / local).resolve()
        except OSError as error:
            raise FileLinkNotFoundError(f"Папка не найдена: «{folder}»") from error
        if not self._listed(resolved, root):
            raise self._outside_workspace(folder)
        if not resolved.is_dir():
            raise FileLinkNotFoundError(f"Папка не найдена: «{folder}»")
        return resolved

    def _listed(self, resolved: Path, root: Path) -> bool:
        """Путь внутри рабочей папки и не в снимках проектов (`.projects`)."""
        return (
            resolved.is_relative_to(root) and self.workspace.service_folder(resolved) != ".projects"
        )

    def _outside_workspace(self, folder: str) -> WorkspacePathError:
        return WorkspacePathError(
            f"Просмотр «{folder}» отклонён: показывается только рабочая папка "
            f"{self._host(self.workspace.root)}, без снимков проектов .projects. "
            "Папки живых правил называет project_list"
        )

    def _entries(self, directory: Path) -> list[_Entry]:
        """Видимые записи каталога: папки, затем файлы, по имени без учёта регистра."""
        root = self.workspace.root.resolve()
        found: list[_Entry] = []
        with os.scandir(directory) as scan:
            for item in scan:
                if item.name.startswith("."):
                    continue
                link = item.is_symlink() or item.is_junction()
                if link and not self._link_inside(directory / item.name, root):
                    continue
                try:
                    folder = item.is_dir()
                except OSError:
                    folder = False
                found.append(_Entry(item.name, folder, link))
        return sorted(
            found, key=lambda entry: (not entry.folder, entry.name.casefold(), entry.name)
        )

    def _link_inside(self, path: Path, root: Path) -> bool:
        try:
            return self._listed(path.resolve(strict=True), root)
        except (OSError, RuntimeError):
            # Битая или зацикленная ссылка: куда ведёт, неизвестно.
            return False

    def _row(
        self, directory: Path, entry: _Entry, hashes: bool, projects: dict[str, list[str]]
    ) -> dict[str, Any]:
        path = directory / entry.name
        row: dict[str, Any] = {
            "type": "folder" if entry.folder else "file",
            "name": entry.name,
            "path": self._shown(path),
        }
        if entry.folder:
            return row
        try:
            stat = path.stat()
            row["size_bytes"] = stat.st_size
            row["modified_at"] = datetime.fromtimestamp(stat.st_mtime, UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            if hashes:
                row["sha256"], row["size_bytes"] = _hash_file(path)
        except FileNotFoundError:
            # Файл удалили после чтения каталога: строка остаётся, чтобы смещения не поехали.
            return {
                "type": "file",
                "name": entry.name,
                "path": self._shown(path),
                "missing": True,
            }
        # Каталог уже после `resolve`: обычный файл не требует ещё одного обращения к диску.
        key = identity_path(path) if entry.link else path_key(path)
        if key in projects:
            row["project_ids"] = projects[key]
        return row

    def _shown(self, path: Path) -> str:
        """Путь агента без `resolve`: ссылка показывается своим именем."""
        return self.settings.path_map.to_host(str(path))
