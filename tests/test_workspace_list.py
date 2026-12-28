"""Инструмент `workspace_list` (спецификация `mcp-service`, rules-save-guard)."""

import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from kd_rules_mcp.errors import FileLinkNotFoundError, Kd2Error, WorkspacePathError
from kd_rules_mcp.server import READ_ONLY_HIDDEN, TOOL_EFFECTS, error_payload
from kd_rules_mcp.service import Kd2Service, PathMap, Settings
from kd_rules_mcp.service import workspace_list as module
from tests.test_save_guard import link_folder

DATA = Path(__file__).parent / "data"


def _service(tmp_path: Path, **overrides: Any) -> Kd2Service:
    fields: dict[str, Any] = {
        "cache_dir": tmp_path / "cache",
        "workspace": tmp_path / "ws",
        "projects_file": tmp_path / "no-projects.yaml",
    }
    return Kd2Service(Settings(**(fields | overrides)))


def _write(service: Kd2Service, name: str, data: bytes = b"data") -> Path:
    path = service.workspace.root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _names(result: dict[str, Any]) -> list[str]:
    return [item["name"] for item in result["items"]]


def _refused(service: Kd2Service, folder: str, kind: type[Kd2Error]) -> dict[str, Any]:
    with pytest.raises(kind) as caught:
        service.workspace_list(folder)
    return error_payload(caught.value, service)


def test_first_level_only(tmp_path: Path) -> None:
    service = _service(tmp_path)
    for name in ("б.xml", "А.xml", "b.xml", "B/deep/inner.xml", "a/x.xml", ".hidden", ".live/log"):
        _write(service, name)
    result = service.workspace_list()
    root = str(service.workspace.root.resolve())
    assert result["workspace"] == result["folder"] == root
    assert _names(result) == ["a", "B", "b.xml", "А.xml", "б.xml"]
    folder, file = result["items"][0], result["items"][2]
    assert folder == {"type": "folder", "name": "a", "path": os.path.join(root, "a")}
    assert file["type"] == "file" and file["size_bytes"] == 4
    assert file["modified_at"].endswith("Z") and "sha256" not in file
    assert "project_ids" not in file


def test_folder_by_name_and_agent_path(tmp_path: Path) -> None:
    """Папку из прошлого ответа принимают по имени и по пути; пути файлов — другие инструменты."""
    agent = r"D:\Agent\ws"
    ws = tmp_path / "ws"
    service = _service(tmp_path, path_map=PathMap.parse(f"{agent}={ws.resolve()}"))
    (ws / "Обмен БП" / "sub").mkdir(parents=True)
    shutil.copy(DATA / "exchange_rules.xml", ws / "Обмен БП" / "Правила.xml")
    listed = service.workspace_list()["items"][0]
    assert listed["path"] == agent + r"\Обмен БП"
    results = [service.workspace_list(value) for value in (listed["name"], listed["path"])]
    assert results[0] == results[1]
    assert results[0]["folder"] == listed["path"]
    assert _names(results[0]) == ["sub", "Правила.xml"]
    assert str(ws.resolve()) not in str(results)
    file = results[0]["items"][1]["path"]
    assert service.rules_open(file)["source_path"] == file
    assert service.download_link(file)["path"] == file
    assert _names(service.workspace_list("Обмен БП/sub")) == []
    assert service.workspace_list(agent)["folder"] == agent


def test_pages_give_every_row_once(tmp_path: Path) -> None:
    service = _service(tmp_path)
    for number in range(7):
        _write(service, f"{number}.xml")
        (service.workspace.root / f"d{number}").mkdir()
    names: list[str] = []
    offset = 0
    while True:
        page = service.workspace_list(offset=offset, limit=4)
        assert page["total"] == 14
        names += _names(page)
        offset += len(page["items"])
        if not page["has_more"]:
            break
    assert names == [f"d{n}" for n in range(7)] + [f"{n}.xml" for n in range(7)]
    with pytest.raises(Kd2Error):
        service.workspace_list(offset=-1)


def test_hashes_only_for_page_on_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(tmp_path)
    for number in range(3):
        _write(service, f"{number}.xml", b"%d" % number)
    read: list[str] = []
    original = module._hash_file

    def counted(path: Path) -> tuple[str, int]:
        read.append(path.name)
        return original(path)

    monkeypatch.setattr(module, "_hash_file", counted)
    service.workspace_list()
    assert read == []
    page = service.workspace_list(hashes=True, offset=1, limit=1)
    assert read == ["1.xml"]
    row = page["items"][0]
    assert row["sha256"] == service.download_link(row["path"])["sha256"]


def test_project_ids_of_opened_and_saved_files(tmp_path: Path) -> None:
    """Открытый и каждый сохранённый файл; снимки проектов при этом не разбираются."""
    service = _service(tmp_path)
    path = service.workspace.root / "Правила.xml"
    shutil.copy(DATA / "exchange_rules.xml", path)
    first = service.rules_open(str(path))["project_id"]
    second = service.rules_open(str(path), private=True)["project_id"]
    service.rules_save(second, "one.xml", False, True)
    service.rules_save(second, "two.xml", False, True)
    _write(service, "free.xml")
    restored = Kd2Service(service.settings)
    rows = {item["name"]: item.get("project_ids") for item in restored.workspace_list()["items"]}
    assert rows == {
        "Правила.xml": [first, second],
        "one.xml": [second],
        "two.xml": [second],
        "free.xml": None,
    }
    assert all(project.document is None for project in restored.workspace._projects.values())


def test_missing_file_keeps_its_row(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _service(tmp_path)
    for name in ("a.xml", "b.xml"):
        _write(service, name)
    original = service._entries

    def removed(directory: Path) -> Any:
        entries = original(directory)
        (directory / "a.xml").unlink()
        return entries

    monkeypatch.setattr(service, "_entries", removed)
    result = service.workspace_list(hashes=True)
    assert result["total"] == 2
    assert result["items"][0] == {
        "type": "file",
        "name": "a.xml",
        "path": str(service.workspace.root.resolve() / "a.xml"),
        "missing": True,
    }
    assert "missing" not in result["items"][1]


def test_history_opens_by_explicit_path(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = service.workspace.root / "Обмен" / "rules.xml"
    path.parent.mkdir()
    shutil.copy(DATA / "exchange_rules.xml", path)
    project = service.rules_open(str(path))["project_id"]
    service.rule_update(project, "pko", "Организации", fields={"Наименование": "Новое"})
    saved = service.rules_save(project, str(path), True, True)
    assert _names(service.workspace_list()) == ["Обмен"]
    assert _names(service.workspace_list(".history")) == ["Обмен"]
    versions = service.workspace_list(".history/Обмен/rules.xml")
    assert [item["path"] for item in versions["items"]] == [saved["history_path"]]


@pytest.mark.parametrize(
    "folder",
    ["..", "a/../..", ".projects", ".projects/x", ".PROJECTS", "a/../.projects", "PROJECT"],
)
def test_outside_workspace_is_refused(tmp_path: Path, folder: str) -> None:
    project = tmp_path / "project"
    (project / "secret-name").mkdir(parents=True)
    service = _service(tmp_path, project_dirs={"demo": project}, rules_dirs={"demo": project})
    _write(service, "a/x.xml")
    (service.workspace.root / ".projects").mkdir(exist_ok=True)
    error = _refused(service, str(project) if folder == "PROJECT" else folder, WorkspacePathError)
    assert error["code"] == "path_outside_workspace"
    assert "secret-name" not in str(error)


def test_links_are_followed_only_inside(tmp_path: Path) -> None:
    service = _service(tmp_path)
    root = service.workspace.root
    outside = tmp_path / "outside"
    (outside / "secret-name").mkdir(parents=True)
    _write(service, "real/x.xml")
    (root / ".projects").mkdir(exist_ok=True)
    link_folder(root / "in", root / "real")
    link_folder(root / "out", outside)
    link_folder(root / "snapshots", root / ".projects")
    assert _names(service.workspace_list()) == ["in", "real"]
    assert _names(service.workspace_list("in")) == ["x.xml"]
    for name in ("out", "out/secret-name", "snapshots"):
        error = _refused(service, name, WorkspacePathError)
        assert error["code"] == "path_outside_workspace"


def test_missing_folder_and_file_are_not_found(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _write(service, "a.xml")
    for folder in ("none", "a.xml", ".history"):
        error = _refused(service, folder, FileLinkNotFoundError)
        assert error["code"] == "file_not_found"
        assert folder in error["message"] and str(service.workspace.root) not in error["message"]


def test_tool_is_read_only() -> None:
    assert TOOL_EFFECTS["workspace_list"][0] == "read"
    assert "read" not in READ_ONLY_HIDDEN
