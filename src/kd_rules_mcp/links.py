"""Ссылки внутри папок, куда пишет сервер.

Проверка самой папки (`resolve`) не видит ссылку глубже: запись по ней ушла бы в чужую папку.
"""

from collections.abc import Iterable
from pathlib import Path

from kd_rules_mcp.errors import WorkspacePathError


def linked_part(root: Path, path: str | Path) -> Path | None:
    """Первая часть относительного пути, которая внутри `root` — ссылка; нет такой — `None`."""
    current = root
    for part in Path(path).parts:
        current = current / part
        if current.is_symlink() or current.is_junction():
            return current
    return None


def refuse_links(root: Path, paths: Iterable[str | Path]) -> None:
    """Отказ, если хоть один файл внутри `root` пишется через ссылку. На диске ничего не меняет."""
    for path in paths:
        link = linked_part(root, path)
        if link is not None:
            raise WorkspacePathError(
                f"Файлы не записаны: «{link.relative_to(root).as_posix()}» в папке «{root.name}» — "
                "ссылка, запись ушла бы в другое место. Уберите ссылку или выберите другую папку"
            )
