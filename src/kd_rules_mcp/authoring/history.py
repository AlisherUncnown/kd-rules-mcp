"""Прежние версии файлов рабочей папки (design rules-save-guard, Р4).

Копия лежит в `<корень>/.history/<путь файла от корня>/<время UTC>-<8 знаков SHA-256>.xml`.
Имя версии — латиница, цифры и дефис: `rules_open` даёт по нему обычный идентификатор проекта.
Модуль ничего не решает о замене: копию до записи и чистку после неё вызывает `RulesWorkspace.save`.
"""

import hashlib
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

logger = logging.getLogger("kd_rules_mcp")

HISTORY_DIR = ".history"
# Столько последних версий остаётся у каждого файла.
KEEP_VERSIONS = 30
_TIME_FORMAT = "%Y%m%dT%H%M%S%fZ"
_VERSION_NAME = re.compile(r"([0-9]{8}T[0-9]{12}Z)-[0-9a-f]{8}\.xml")


def version_folder(root: Path, path: Path) -> Path:
    """Папка версий файла `path`; оба пути уже прошли `resolve`, `path` внутри `root`."""
    return root / HISTORY_DIR / path.relative_to(root)


def store_version(folder: Path, data: bytes) -> Path:
    """Пишет прежние байты файла новой версией. Не записалось — `OSError`, обрывка не остаётся.

    Время версии строго больше последней записанной: иначе две замены в одном такте часов или
    часы, переведённые назад, поставили бы новую версию раньше старых, и чистка удалила бы её.
    Последняя версия уже с этим содержимым (прошлая запись файла не удалась) — возвращается она:
    иначе повторы неудачной записи вытеснили бы настоящие прежние версии.
    """
    folder.mkdir(parents=True, exist_ok=True)
    moment = datetime.now(UTC)
    versions = _versions(folder)
    if versions:
        last_moment, last = versions[-1]
        if last.read_bytes() == data:
            return last
        try:
            moment = max(moment, last_moment + timedelta(microseconds=1))
        except OverflowError as error:
            raise OSError(f"у версии {last.name} недопустимое время") from error
    digest = hashlib.sha256(data).hexdigest()[:8]
    target = folder / f"{moment.strftime(_TIME_FORMAT)}-{digest}.xml"
    # `x`: одноимённую версию другого процесса не заменяем, отказ лучше потери.
    with target.open("xb") as handle:
        try:
            handle.write(data)
            handle.flush()
        except OSError:
            handle.close()
            target.unlink(missing_ok=True)
            raise
    return target


def prune_versions(folder: Path, keep: int = KEEP_VERSIONS) -> None:
    """Удаляет версии старше последних `keep`. Чужие имена не трогает, сбой — только в лог."""
    try:
        extra = _versions(folder)[:-keep]
    except OSError as error:
        logger.warning("Прежние версии %s не прочитаны: %s", folder, error)
        return
    for _moment, path in extra:
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            logger.warning("Прежняя версия %s не удалена: %s", path, error)


def _versions(folder: Path) -> list[tuple[datetime, Path]]:
    """Версии папки от старой к новой. Своей считается только запись с именем по шаблону."""
    found: list[tuple[datetime, Path]] = []
    for path in folder.iterdir():
        match = _VERSION_NAME.fullmatch(path.name)
        if match is None or path.is_symlink() or not path.is_file():
            continue
        try:
            moment = datetime.strptime(match[1], _TIME_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            continue
        found.append((moment, path))
    return sorted(found)
