"""Прежние версии файлов рабочей папки (`authoring/history.py`, rules-save-guard)."""

import hashlib
import logging
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from kd_rules_mcp.authoring import history
from kd_rules_mcp.authoring import workspace as workspace_module
from kd_rules_mcp.authoring.history import (
    KEEP_VERSIONS,
    prune_versions,
    store_version,
    version_folder,
)
from kd_rules_mcp.errors import FileChangedError, Kd2Error
from kd_rules_mcp.server import error_payload
from kd_rules_mcp.service import Kd2Service, Settings
from tests.test_save_guard import link_folder

DATA = Path(__file__).parent / "data"
NAME = "Наименование"


def _service(tmp_path: Path, **overrides: Any) -> Kd2Service:
    fields: dict[str, Any] = {
        "cache_dir": tmp_path / "cache",
        "workspace": tmp_path / "ws",
        "projects_file": tmp_path / "no-projects.yaml",
    }
    return Kd2Service(Settings(**(fields | overrides)))


def _open(service: Kd2Service, folder: Path, name: str = "rules.xml") -> tuple[str, Path]:
    folder.mkdir(parents=True, exist_ok=True)
    path = Path(shutil.copy(DATA / "exchange_rules.xml", folder / name))
    return service.rules_open(str(path))["project_id"], path


def _save(service: Kd2Service, project: str, path: Path | str, text: str = "") -> dict[str, Any]:
    if text:
        service.rule_update(project, "pko", "Организации", fields={NAME: text})
    return service.rules_save(project, str(path), True, True)


def _files(folder: Path) -> list[Path]:
    return sorted(path for path in folder.rglob("*") if path.is_file())


# --- Модуль --------------------------------------------------------------------------------------


def test_version_name_and_place(tmp_path: Path) -> None:
    folder = version_folder(tmp_path, tmp_path / "Обмен" / "Правила.xml")
    assert folder == tmp_path / ".history" / "Обмен" / "Правила.xml"
    path = store_version(folder, b"old")
    digest = hashlib.sha256(b"old").hexdigest()[:8]
    assert re.fullmatch(rf"\d{{8}}T\d{{12}}Z-{digest}\.xml", path.name)
    assert path.read_bytes() == b"old"


def test_versions_keep_order_when_clock_stands_or_goes_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Часы назад: новая версия всё равно последняя, чистка её не удаляет."""
    moments = [datetime(2030, 1, 2, tzinfo=UTC)] * 3 + [datetime(2020, 1, 1, tzinfo=UTC)] * 3

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return moments.pop(0)

    monkeypatch.setattr(history, "datetime", Clock)
    paths = []
    for number in range(6):
        paths.append(store_version(tmp_path, b"%d" % number))
        prune_versions(tmp_path, 2)
    assert [path.read_bytes() for path in _files(tmp_path)] == [b"4", b"5"]
    assert _files(tmp_path) == paths[-2:]


def test_prune_keeps_foreign_files(tmp_path: Path) -> None:
    foreign = [
        "notes.txt",
        "20200101T000000000000Z-ZZZZZZZZ.xml",
        "20201399T000000000000Z-00000000.xml",
        "20200101T000000000000Z-00000000.xml.bak",
        "copy 20200101T000000000000Z-00000000.xml",
    ]
    for name in foreign:
        (tmp_path / name).write_bytes(b"keep")
    nested = tmp_path / "20200101T000000000000Z-11111111.xml"
    nested.mkdir()
    stored = [store_version(tmp_path, b"%d" % number) for number in range(4)]
    prune_versions(tmp_path, 1)
    assert {path.name for path in tmp_path.iterdir()} == {*foreign, nested.name, stored[-1].name}


def test_prune_failure_is_logged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    for number in range(3):
        store_version(tmp_path, b"%d" % number)

    def refuse(self: Path, missing_ok: bool = False) -> None:
        raise PermissionError(13, "занят")

    monkeypatch.setattr(Path, "unlink", refuse)
    with caplog.at_level(logging.WARNING, "kd_rules_mcp"):
        prune_versions(tmp_path, 1)
    assert caplog.text.count("не удалена") == 2
    prune_versions(tmp_path / "missing")


# --- rules_save ----------------------------------------------------------------------------------


def test_save_keeps_previous_version_and_reopens_it(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws" / "Обмен", "Правила.xml")
    before = path.read_bytes()
    result = _save(service, project, path, "Новое")
    copy = Path(result["history_path"])
    assert copy.parent == service.workspace.root.resolve() / ".history" / "Обмен" / "Правила.xml"
    assert copy.read_bytes() == before
    opened = service.rules_open(result["history_path"])["project_id"]
    assert re.fullmatch(r"[A-Za-z0-9_.-]+", opened)
    names = [
        service.rules_get(item, "pko", "Организации", "", 1)["fields"][NAME]
        for item in (opened, project)
    ]
    assert names == ["Справочник: Организации", "Новое"]
    # Вернуть прежнюю версию: сохранить её проект поверх файла.
    _save(service, opened, path)
    assert path.read_bytes() == before


def test_save_same_content_adds_no_version(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")
    _save(service, project, path, "Новое")
    count = len(_files(service.workspace.root / ".history"))
    result = _save(service, project, path)
    assert "history_path" not in result
    assert len(_files(service.workspace.root / ".history")) == count


def test_save_new_file_adds_no_version(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project, _ = _open(service, tmp_path / "src")
    assert "history_path" not in _save(service, project, "new.xml")
    assert not (service.workspace.root / ".history").exists()


def test_save_keeps_last_versions_of_each_file(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")
    other, other_path = _open(service, tmp_path / "ws", "other.xml")
    _save(service, other, other_path, "Другой")
    contents = []
    for number in range(35):
        contents.append(path.read_bytes())
        _save(service, project, path, f"Правка {number}")
    root = service.workspace.root / ".history"
    assert KEEP_VERSIONS == 30
    assert [item.read_bytes() for item in _files(root / "rules.xml")] == contents[-30:]
    assert len(_files(root / "other.xml")) == 1


@pytest.mark.parametrize("nested", [True, False])
def test_save_in_rules_dir_makes_no_copy(tmp_path: Path, nested: bool) -> None:
    """`rules_dir` хранит историю в git — и тогда, когда лежит внутри рабочей папки."""
    rules = tmp_path / ("ws/live" if nested else "project/rules")
    service = _service(tmp_path, rules_dirs={"demo": rules})
    project, path = _open(service, rules)
    result = _save(service, project, path, "Новое")
    assert "history_path" not in result
    assert "Новое" in path.read_text(encoding="utf-8-sig")
    assert _files(rules) == [path]
    assert not (service.workspace.root / ".history").exists()


@pytest.mark.parametrize("same", [False, True])
def test_save_copies_when_workspace_lies_in_rules_dir(tmp_path: Path, same: bool) -> None:
    service = _service(tmp_path, rules_dirs={"demo": tmp_path / "ws" if same else tmp_path})
    project, path = _open(service, tmp_path / "ws")
    before = path.read_bytes()
    assert Path(_save(service, project, path, "Новое")["history_path"]).read_bytes() == before


@pytest.mark.parametrize("stage", ["folder", "write", "year"])
def test_save_refuses_when_copy_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")
    before = path.read_bytes()
    blocked = service.workspace.root / ".history"
    if stage == "folder":
        blocked.write_bytes(b"file instead of folder")
    elif stage == "year":
        blocked = blocked / "rules.xml" / "99991231T235959999999Z-00000000.xml"
        blocked.parent.mkdir(parents=True)
        blocked.write_bytes(b"")
    else:

        def full(folder: Path, data: bytes) -> Path:
            raise OSError(28, "No space left on device", str(folder))

        monkeypatch.setattr("kd_rules_mcp.authoring.workspace.store_version", full)
    with pytest.raises(Kd2Error, match="не заменён") as caught:
        _save(service, project, path, "Новое")
    payload = error_payload(caught.value, service)
    assert payload["code"] == "rejected"
    assert str(service.workspace.root) not in payload["message"]
    assert path.read_bytes() == before
    assert service.workspace.get(project).modified is True
    # Препятствие убрали — то же сохранение проходит.
    monkeypatch.undo()
    if stage != "write":
        blocked.unlink()
    assert Path(_save(service, project, path)["history_path"]).read_bytes() == before


def test_save_leaves_no_partial_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Диск кончился посреди копии: обрывка нет."""
    real_open = Path.open

    class Full:
        def __init__(self, handle: Any) -> None:
            self.handle = handle

        def __enter__(self) -> "Full":
            return self

        def __exit__(self, *_: object) -> None:
            self.handle.close()

        def close(self) -> None:
            self.handle.close()

        def write(self, data: bytes) -> int:
            self.handle.write(data[:1])
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "open", lambda self, *args: Full(real_open(self, *args)))
    with pytest.raises(OSError, match="No space"):
        store_version(tmp_path / "v", b"data")
    assert _files(tmp_path) == []


def _failing_write(monkeypatch: pytest.MonkeyPatch, target: Path, times: int = 1) -> None:
    """Диск кончается посреди записи `target`: на нём остаётся обрывок."""
    real = workspace_module._put
    left = [times]

    def put(handle: Any, data: bytes) -> None:
        if Path(handle.name) == target.resolve() and left[0]:
            left[0] -= 1
            real(handle, data[:100])
            raise OSError(28, "No space left on device", handle.name)
        real(handle, data)

    monkeypatch.setattr(workspace_module, "_put", put)


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("seen", [False, True])
def test_save_failed_write_restores_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, live: bool, seen: bool
) -> None:
    """Обрывок не остаётся на месте прежнего файла, повтор называет настоящую прежнюю версию."""
    folder = tmp_path / ("live" if live else "ws")
    service = _service(tmp_path, rules_dirs={"demo": tmp_path / "live"})
    project, path = _open(service, folder)
    if not seen:
        path = Path(shutil.copy(path, folder / "other.xml"))
    before = path.read_bytes()
    _failing_write(monkeypatch, path)
    with pytest.raises(Kd2Error, match="прежнее содержимое возвращено") as caught:
        _save(service, project, path, "Новое")
    assert str(tmp_path) not in error_payload(caught.value, service)["message"]
    assert path.read_bytes() == before
    result = _save(service, project, path)
    assert ("replaced" in result) is not seen
    if not seen:
        assert result["replaced"]["sha256"] == hashlib.sha256(before).hexdigest()


def test_save_failed_write_leaves_no_new_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    project, _path = _open(service, tmp_path / "src")
    target = service.workspace.root / "new.xml"
    _failing_write(monkeypatch, target)
    with pytest.raises(Kd2Error, match="не записан"):
        _save(service, project, target)
    assert not target.exists()


def test_save_over_folder_is_refused(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project, _path = _open(service, tmp_path / "src")
    target = service.workspace.root / "folder.xml"
    target.mkdir()
    with pytest.raises(Kd2Error) as caught:
        _save(service, project, target)
    assert error_payload(caught.value, service)["code"] == "rejected"
    assert target.is_dir()


@pytest.mark.parametrize("same", [False, True])
def test_save_keeps_file_created_at_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, same: bool
) -> None:
    """Чужой файл появился перед самой записью: он цел, даже если байты в нём те же."""
    service = _service(tmp_path)
    project, _path = _open(service, tmp_path / "src")
    target = service.workspace.root / "new.xml"
    real = workspace_module.RulesWorkspace._write
    foreign: list[bytes] = []

    def write(self: Any, path: Path, data: bytes, *rest: Any) -> None:
        foreign.append(data if same else b"foreign")
        path.write_bytes(foreign[0])
        real(self, path, data, *rest)

    monkeypatch.setattr(workspace_module.RulesWorkspace, "_write", write)
    with pytest.raises(FileChangedError):
        _save(service, project, target)
    assert target.read_bytes() == foreign[0]


def test_save_read_only_file(tmp_path: Path) -> None:
    """Файл только для чтения: те же байты — успех без записи, другие — отказ, файл цел."""
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")
    _save(service, project, path)
    before, moment = path.read_bytes(), path.stat().st_mtime_ns
    path.chmod(0o444)
    try:
        if os.access(path, os.W_OK):
            pytest.skip("Запрет записи не действует (root)")
        assert "history_path" not in _save(service, project, path)
        assert path.stat().st_mtime_ns == moment
        with pytest.raises(Kd2Error, match="открыть его для записи не удалось"):
            _save(service, project, path, "Новое")
        assert path.read_bytes() == before
    finally:
        path.chmod(0o644)


def test_save_same_content_is_not_written(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Повтор после сбоя снимка: байты те же, файл не переписывается, снимок обновлён."""
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")

    def refuse(project_id: str) -> None:
        raise PermissionError(13, "занят")

    service.rule_update(project, "pko", "Организации", fields={NAME: "Новое"})
    with monkeypatch.context() as patch:
        patch.setattr(service.workspace, "snapshot", refuse)
        assert _save(service, project, path)["snapshot_saved"] is False
    _failing_write(monkeypatch, path)
    assert "snapshot_saved" not in _save(service, project, path)
    restored = Kd2Service(service.settings)
    assert restored.workspace.get(project).known_versions == (
        service.workspace.get(project).known_versions
    )


@pytest.mark.parametrize("depth", [".history", ".history/sub", ".history/sub/rules.xml"])
def test_save_does_not_follow_link_in_history(tmp_path: Path, depth: str) -> None:
    """Ссылка на месте папки версий: копия ушла бы в чужую папку, поэтому файл не заменяется."""
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws" / "sub")
    outside = tmp_path / "outside"
    outside.mkdir()
    link = service.workspace.root / depth
    link.parent.mkdir(parents=True, exist_ok=True)
    link_folder(link, outside)
    before = path.read_bytes()
    with pytest.raises(Kd2Error, match="ссылка на другую папку"):
        _save(service, project, path, "Новое")
    assert path.read_bytes() == before
    assert list(outside.iterdir()) == []


def test_save_refuses_hard_link_to_version(tmp_path: Path) -> None:
    """Файл восстановлен жёсткой ссылкой на копию: запись в него испортила бы историю."""
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")
    copy = Path(_save(service, project, path, "Вторая")["history_path"])
    first = copy.read_bytes()
    path.unlink()
    try:
        os.link(copy, path)
    except OSError as error:
        pytest.skip(f"Файловая система без жёстких ссылок: {error}")
    other = service.rules_open(str(path), private=True)["project_id"]
    with pytest.raises(Kd2Error, match="жёсткая ссылка"):
        _save(service, other, path, "Третья")
    assert copy.read_bytes() == first
    # Обычная копия вместо ссылки снимает отказ.
    path.unlink()
    path.write_bytes(first)
    _save(service, other, path)
    assert copy.read_bytes() == first


def test_save_names_copy_when_restore_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")
    before = path.read_bytes()
    _failing_write(monkeypatch, path, times=2)
    with pytest.raises(Kd2Error, match="состояние не удалось") as caught:
        _save(service, project, path, "Новое")
    copy = re.search(r"\.history/rules\.xml/\S+\.xml", str(caught.value))
    assert copy is not None
    assert (service.workspace.root / copy.group()).read_bytes() == before


def test_save_failed_writes_do_not_push_versions_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Повторы неудачной записи не размножают одну версию и не вытесняют прежние."""
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")
    for number in range(3):
        _save(service, project, path, f"Версия {number}")
    history_folder = service.workspace.root / ".history"
    earlier = [item.read_bytes() for item in _files(history_folder)]
    current = path.read_bytes()
    real = workspace_module._put

    def refuse(handle: Any, data: bytes) -> None:
        if data != current:
            raise PermissionError(13, "занят")
        real(handle, data)

    monkeypatch.setattr(workspace_module, "_put", refuse)
    service.rule_update(project, "pko", "Организации", fields={NAME: "Новое"})
    for _ in range(35):
        with pytest.raises(Kd2Error, match="не записан"):
            _save(service, project, path)
    monkeypatch.undo()
    _save(service, project, path)
    assert [item.read_bytes() for item in _files(history_folder)] == [*earlier, current]


def test_save_reports_replacement_when_snapshot_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Файл уже заменён: сбой снимка не прячет ни замену, ни путь прежней версии."""
    service = _service(tmp_path)
    project, _path = _open(service, tmp_path / "src")
    target = Path(shutil.copy(DATA / "exchange_rules.xml", service.workspace.root / "x.xml"))
    before = target.read_bytes()
    service.rule_update(project, "pko", "Организации", fields={NAME: "Новое"})

    def refuse(project_id: str) -> None:
        raise PermissionError(13, "занят")

    monkeypatch.setattr(service.workspace, "snapshot", refuse)
    result = service.rules_save(project, str(target), True, True)
    assert result["snapshot_saved"] is False
    assert result["replaced"]["sha256"] == hashlib.sha256(before).hexdigest()
    assert Path(result["history_path"]).read_bytes() == before
    monkeypatch.undo()
    assert "snapshot_saved" not in _save(service, project, target)


def test_save_refuses_change_made_while_copying(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Чужая правка, попавшая во время копирования прежней версии, не теряется."""
    service = _service(tmp_path)
    project, path = _open(service, tmp_path / "ws")

    def slow(folder: Path, data: bytes) -> Path:
        copy = store_version(folder, data)
        path.write_bytes(data + b"\n")
        return copy

    monkeypatch.setattr("kd_rules_mcp.authoring.workspace.store_version", slow)
    with pytest.raises(FileChangedError):
        _save(service, project, path, "Новое")
    assert path.read_bytes().endswith(b"\n")
    assert b"\xd0\x9d\xd0\xbe\xd0\xb2\xd0\xbe\xd0\xb5" not in path.read_bytes()
