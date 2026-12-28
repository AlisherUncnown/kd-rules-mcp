"""Защита rules_save от замены чужой правки (спецификация `rules-authoring`, rules-save-guard)."""

import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from kd_rules_mcp.authoring import workspace as workspace_module
from kd_rules_mcp.authoring.workspace import identity_path
from kd_rules_mcp.errors import (
    FileChangedError,
    Kd2Error,
    RulesSaveErrorsError,
    WorkspacePathError,
)
from kd_rules_mcp.kd2.rules_io import load_rules
from kd_rules_mcp.server import error_payload
from kd_rules_mcp.service import Kd2Service, PathMap, Settings
from kd_rules_mcp.service.file_links import _hash_file
from tests.test_service_registration_retarget import setup as retarget_setup

DATA = Path(__file__).parent / "data"
NAME = "Наименование"


def _service(tmp_path: Path, **overrides: Any) -> Kd2Service:
    fields: dict[str, Any] = {
        "cache_dir": tmp_path / "cache",
        "workspace": tmp_path / "ws",
        "projects_file": tmp_path / "no-projects.yaml",
    }
    return Kd2Service(Settings(**(fields | overrides)))


def _rules(folder: Path, name: str = "rules.xml") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return Path(shutil.copy(DATA / "exchange_rules.xml", folder / name))


def link_folder(link: Path, target: Path) -> None:
    """Ссылка на папку. На Windows без прав на символические ссылки — точка подключения."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


def _open(service: Kd2Service, path: Path, *, private: bool = False) -> str:
    return service.rules_open(str(path), private=private)["project_id"]


def _rename(service: Kd2Service, project: str, text: str) -> None:
    service.rule_update(project, "pko", "Организации", fields={NAME: text})


def _name(service: Kd2Service, project: str) -> str:
    return service.rules_get(project, "pko", "Организации", "", 1)["fields"][NAME]


def _save(service: Kd2Service, project: str, path: Path | str, **options: Any) -> dict[str, Any]:
    arguments: dict[str, Any] = {"overwrite": True, "acknowledge_errors": True} | options
    return service.rules_save(project, str(path), **arguments)


def _changed(service: Kd2Service, project: str, path: Path | str, **options: Any) -> dict[str, Any]:
    """Отказ `file_changed`: файл на диске и снимок проекта прежние."""
    target = Path(path)
    before = target.read_bytes() if target.is_file() else None
    with pytest.raises(FileChangedError) as caught:
        _save(service, project, path, **options)
    assert (target.read_bytes() if target.is_file() else None) == before
    payload = error_payload(caught.value, service)
    assert payload["code"] == "file_changed"
    return payload


def _sha(path: Path) -> str:
    return _hash_file(path)[0]


def _meta(service: Kd2Service, project: str) -> Path:
    return service.workspace.root / ".projects" / project / "meta.json"


def _patch_meta(path: Path, *drop: str, **values: Any) -> None:
    meta = json.loads(path.read_text(encoding="utf-8"))
    for key in drop:
        meta.pop(key)
    path.write_text(json.dumps(meta | values), encoding="utf-8")


def _external_edit(path: Path) -> str:
    """Правка вне сервера: то же число байт, прежнее время файла."""
    stat = path.stat()
    data = path.read_bytes()
    changed = data.replace("Организации".encode(), "Организацию".encode(), 1)
    assert changed != data and len(changed) == len(data)
    path.write_bytes(changed)
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    return _sha(path)


# --- Порядок решений при сохранении --------------------------------------------------------------


def test_save_refuses_file_changed_by_other_project(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    first, second = _open(service, path), _open(service, path, private=True)
    _rename(service, first, "Первый")
    _rename(service, second, "Второй")
    _save(service, first, path)
    payload = _changed(service, second, path)
    assert payload["sha256"] == _sha(path)
    assert payload["path"] == str(path.resolve())
    assert payload["modified_at"].endswith("Z")
    assert "rules_diff" in payload["message"] and "expected_sha256" in payload["message"]
    assert _name(service, second) == "Второй"
    assert service.workspace.get(second).modified is True


def test_save_refuses_external_edit_in_rules_dir(tmp_path: Path) -> None:
    rules = tmp_path / "project" / "rules"
    path = _rules(rules)
    service = _service(tmp_path, rules_dirs={"demo": rules})
    project = _open(service, path)
    digest = _external_edit(path)
    assert _changed(service, project, path)["sha256"] == digest


def test_save_repeats_own_file(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    for text in ("Раз", "Два", "Три"):
        _rename(service, project, text)
        result = _save(service, project, path)
        assert "replaced" not in result
        assert text in path.read_text(encoding="utf-8-sig")


def test_save_accepts_new_time_with_same_content(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    os.utime(path, (1, 1))
    _rename(service, project, "Правка")
    _save(service, project, path)
    assert "Правка" in path.read_text(encoding="utf-8-sig")


def test_save_refuses_after_restart(tmp_path: Path) -> None:
    """Перезапуск: помнится и открытый файл, и каждый сохранённый, а не только последний."""
    service = _service(tmp_path)
    path = _rules(tmp_path / "src")
    project = _open(service, path)
    for name in ("one.xml", "two.xml"):
        _save(service, project, name)
    root = service.workspace.root
    restored = Kd2Service(service.settings)
    _external_edit(root / "one.xml")
    _changed(restored, project, root / "one.xml")
    _save(restored, project, "two.xml")


def test_save_over_unseen_file_reports_replaced(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    other = service.workspace.root / "other.xml"
    other.write_bytes(b"someone else's file")
    digest = _sha(other)
    result = _save(service, project, "other.xml")
    assert result["replaced"] == {"sha256": digest, "known": False}
    assert Path(result["history_path"]).read_bytes() == b"someone else's file"
    # Теперь файл проекту известен.
    assert "replaced" not in _save(service, project, "other.xml")
    _external_edit(other)
    _changed(service, project, other)


def test_save_checks_file_before_rules(tmp_path: Path) -> None:
    """Ошибки правил не заслоняют `file_changed`: иначе агент правит их, не зная о чужой версии."""
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    service.rule_update(
        project, "pko", "Организации", fields={"ПередВыгрузкой": "Выполнить(Алгоритмы.НетТакого);"}
    )
    with pytest.raises(RulesSaveErrorsError):
        _save(service, project, path, acknowledge_errors=False)
    _external_edit(path)
    _changed(service, project, path, acknowledge_errors=False)


@pytest.mark.parametrize("stage", ["validation", "line_endings"])
@pytest.mark.parametrize("seen", [True, False])
def test_save_rechecks_file_before_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stage: str, seen: bool
) -> None:
    """Файл изменили во время проверки правил или сверки концов строк — он не заменён."""
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path if seen else _rules(tmp_path / "src"))
    if stage == "validation":
        module, name = sys.modules["kd_rules_mcp.service.rules"], "validation_report"
    else:
        module, name = workspace_module, "preserve_line_endings"
    original = getattr(module, name)

    def edited(*args: Any) -> Any:
        _external_edit(path)
        return original(*args)

    monkeypatch.setattr(module, name, edited)
    with pytest.raises(FileChangedError):
        _save(service, project, path)
    assert "Организацию" in path.read_text(encoding="utf-8-sig")


def test_save_without_overwrite_refuses_file_created_meanwhile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    target = service.workspace.root / "new.xml"
    original = workspace_module.dump_rules

    def created(document: Any) -> bytes:
        target.write_bytes(b"other")
        return original(document)

    monkeypatch.setattr(workspace_module, "dump_rules", created)
    with pytest.raises(Kd2Error, match="уже существует"):
        _save(service, project, "new.xml", overwrite=False)
    assert target.read_bytes() == b"other"


def test_save_path_in_error_is_agent_path(tmp_path: Path) -> None:
    rules = tmp_path / "rules"
    path = _rules(rules)
    agent = r"D:\Agent\Правила"
    service = _service(
        tmp_path, rules_dirs={"demo": rules}, path_map=PathMap.parse(f"{agent}={rules.resolve()}")
    )
    project = _open(service, path)
    _external_edit(path)
    with pytest.raises(FileChangedError) as caught:
        _save(service, project, agent + r"\rules.xml")
    payload = error_payload(caught.value, service)
    assert payload["path"] == agent + r"\rules.xml"
    assert payload["path"] in payload["message"]
    assert str(rules.resolve()) not in json.dumps(payload, ensure_ascii=False)


def test_save_knows_hard_link_as_same_file(tmp_path: Path) -> None:
    """Второе имя того же файла: проект его видел, хотя путь другой."""
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    alias = path.with_name("alias.xml")
    try:
        os.link(path, alias)
    except OSError as error:
        pytest.skip(f"Файловая система без жёстких ссылок: {error}")
    project = _open(service, path)
    _external_edit(path)
    _changed(service, project, alias)
    _save(service, project, alias, expected_sha256=_sha(alias))
    # Записано через второе имя — первое тоже известно.
    assert "replaced" not in _save(service, project, path)


# --- Что помнит проект ---------------------------------------------------------------------------


def test_known_versions_after_open_and_save(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "src")
    project = _open(service, path)
    _save(service, project, "out.xml")
    out = service.workspace.root / "out.xml"
    expected = {identity_path(path): _sha(path), identity_path(out): _sha(out)}
    assert service.workspace.get(project).known_versions == expected
    meta = json.loads(_meta(service, project).read_text(encoding="utf-8"))
    assert meta["version"] == 1
    assert meta["known_versions"] == expected


def test_known_version_is_hash_of_parsed_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Файл изменился сразу после чтения: проект помнит версию, из которой разобран."""
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    digest = _sha(path)

    def parsed(data: Any) -> Any:
        assert isinstance(data, bytes)
        document = load_rules(data)
        _external_edit(path)
        return document

    monkeypatch.setattr(workspace_module, "load_rules", parsed)
    project = _open(service, path)
    assert service.workspace.get(project).known_versions == {identity_path(path): digest}
    _changed(service, project, path)


def test_known_versions_absent_in_old_snapshot(tmp_path: Path) -> None:
    """Снимок прежнего сервера: неизменённый файл пишется, изменённый даёт отказ."""
    service = _service(tmp_path)
    kept, edited = _rules(tmp_path / "ws", "kept.xml"), _rules(tmp_path / "ws", "edited.xml")
    projects = [_open(service, kept), _open(service, edited)]
    for project in projects:
        _patch_meta(_meta(service, project), "known_versions")
    edited.write_bytes(edited.read_bytes() + b"\n")
    restored = Kd2Service(service.settings)
    _save(restored, projects[0], kept)
    _changed(restored, projects[1], edited)
    # Отказ снимает один повтор с хешем.
    _save(restored, projects[1], edited, expected_sha256=_sha(edited))
    _save(restored, projects[1], edited)


def test_known_versions_of_old_snapshot_use_saved_hash(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    _rename(service, project, "Своя правка")
    _save(service, project, path)
    _patch_meta(_meta(service, project), "known_versions")
    # Время файла не то, что при открытии, но содержимое — последнее сохранение проекта.
    _save(Kd2Service(service.settings), project, path)
    _patch_meta(_meta(service, project), "known_versions")
    _external_edit(path)
    _changed(Kd2Service(service.settings), project, path)


@pytest.mark.parametrize("saved", [None, "не base64", "AAAA"])
def test_known_versions_of_old_snapshot_without_saved_hash(
    tmp_path: Path, saved: str | None
) -> None:
    """Проект сохранял файл, но хеша нет: содержимое неизвестно — отказ, а не замена."""
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    _save(service, project, "out.xml")
    _patch_meta(_meta(service, project), "known_versions", saved_sha256=saved)
    _changed(Kd2Service(service.settings), project, service.workspace.root / "out.xml")


def test_known_versions_of_unavailable_source(tmp_path: Path) -> None:
    """Исходного файла при старте нет: проект восстановлен, вернувшийся файл неизвестен."""
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    _patch_meta(_meta(service, project), "known_versions")
    moved = path.rename(path.with_name("moved.xml"))
    restored = Kd2Service(service.settings)
    # Неизвестная версия переживает и следующую запись снимка.
    _rename(restored, project, "Правка")
    moved.rename(path)
    _changed(Kd2Service(service.settings), project, path)


@pytest.mark.parametrize("broken", [None, [], "x", {"a": 1}, {"a": "zz"}, {"a": "A" * 64}])
def test_known_versions_broken_field(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, broken: Any
) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    _patch_meta(_meta(service, project), known_versions=broken)
    restored = Kd2Service(service.settings)
    assert "known_versions" in caplog.text
    # Файл проект видел, хотя версия потеряна: без подтверждения не заменяется.
    _changed(restored, project, path)
    _save(restored, project, path, expected_sha256=_sha(path))
    _save(restored, project, path)


def test_known_versions_keep_valid_entries(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Одна испорченная запись не снимает защиту с остальных файлов."""
    service = _service(tmp_path)
    source, saved = _rules(tmp_path / "ws"), tmp_path / "ws" / "saved.xml"
    project = _open(service, source)
    _save(service, project, saved)
    meta = _meta(service, project)
    versions = json.loads(meta.read_text(encoding="utf-8"))["known_versions"]
    assert len(versions) == 2
    _patch_meta(meta, known_versions=versions | {"junk": "broken"})
    _external_edit(source)
    restored = Kd2Service(service.settings)
    assert "known_versions" in caplog.text
    _changed(restored, project, source)
    _save(restored, project, saved)
    # Пустая карта: последнее сохранение узнаётся по своему хешу, исходный файл — неизвестен.
    _patch_meta(meta, known_versions={})
    restored = Kd2Service(service.settings)
    _changed(restored, project, source)
    _save(restored, project, saved)


def test_save_refuses_unseen_file_created_during_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Файла не было, пока шла проверка правил он появился: `overwrite` его не заменяет."""
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    target = service.workspace.root / "new.xml"
    module = sys.modules["kd_rules_mcp.service.rules"]
    original = module.validation_report

    def report(*args: Any) -> Any:
        target.write_bytes(b"foreign")
        return original(*args)

    monkeypatch.setattr(module, "validation_report", report)
    with pytest.raises(FileChangedError):
        _save(service, project, target)
    assert target.read_bytes() == b"foreign"


def test_removed_file_message_does_not_claim_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    module = sys.modules["kd_rules_mcp.service.rules"]
    original = module.validation_report

    def report(*args: Any) -> Any:
        path.unlink()
        return original(*args)

    monkeypatch.setattr(module, "validation_report", report)
    with pytest.raises(FileChangedError, match="уже нет") as caught:
        _save(service, project, path)
    assert "передан" not in str(caught.value)
    assert not path.exists()


@pytest.mark.parametrize("folder", [".history", ".projects", ".History"])
def test_other_writers_refuse_service_folders(tmp_path: Path, folder: str) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    _rename(service, project, "Новое")
    copy = Path(_save(service, project, path)["history_path"])
    before = copy.read_bytes()
    kit = tmp_path / "ws" / "kit"
    exchange = _rules(kit, "ExchangeRules.xml")
    correspondent = _rules(kit, "CorrespondentExchangeRules.xml")
    calls = [
        lambda: service.handlers_export(project, f"{folder}/out", 10),
        lambda: service.rules_pack(
            "", str(exchange), str(correspondent), "", f"{folder}/kit.zip", True
        ),
        lambda: service.rules_pack("", str(exchange), str(correspondent), "", str(copy), True),
    ]
    for call in calls:
        with pytest.raises(WorkspacePathError, match="служебная папка"):
            call()
    assert copy.read_bytes() == before
    assert not (service.workspace.root / folder / "out").exists()


@pytest.mark.parametrize("known", [True, False])
def test_save_refuses_file_removed_while_comparing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, known: bool
) -> None:
    """Файл удалили при сверке концов строк: `file_changed` без хеша, а не внутренняя ошибка."""
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path if known else _rules(tmp_path / "src"))
    _rename(service, project, "Новое")
    real = workspace_module.preserve_line_endings

    def removed(*args: Any) -> bytes:
        data = real(*args)
        path.unlink()
        return data

    monkeypatch.setattr(workspace_module, "preserve_line_endings", removed)
    with pytest.raises(FileChangedError) as caught:
        _save(service, project, path)
    payload = error_payload(caught.value, service)
    assert payload["code"] == "file_changed"
    assert payload["sha256"] is None and payload["modified_at"] is None
    assert not path.exists()
    assert not (service.workspace.root / ".history").exists()


def test_save_same_bytes_over_unseen_file_is_not_a_replacement(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, _rules(tmp_path / "src"))
    _save(service, project, path)
    other = _open(service, _rules(tmp_path / "src2"))
    moment = path.stat().st_mtime_ns
    result = _save(service, other, path)
    assert "replaced" not in result and "history_path" not in result
    assert path.stat().st_mtime_ns == moment
    # Файл теперь проекту известен.
    _external_edit(path)
    _changed(service, other, path)


@pytest.mark.parametrize("key", ["a\0b", "bad\ud800"])
def test_known_versions_impossible_key(tmp_path: Path, key: str) -> None:
    """Ключ, который не путь или не пишется в UTF-8: остальные файлы сохраняются и защищены."""
    service = _service(tmp_path)
    path, edited = _rules(tmp_path / "ws"), _rules(tmp_path / "ws", "edited.xml")
    projects = [_open(service, path), _open(service, edited)]
    for project in projects:
        known = service.workspace.get(project).known_versions
        _patch_meta(_meta(service, project), known_versions=known | {key: "0" * 64})
    _external_edit(edited)
    restored = Kd2Service(service.settings)
    _rename(restored, projects[0], "Новое")
    saved = _save(restored, projects[0], path)
    assert "history_path" in saved and "snapshot_saved" not in saved
    _changed(restored, projects[1], edited)


# --- Подтверждённая замена -----------------------------------------------------------------------


def test_expected_hash_from_refusal_replaces_file(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    _external_edit(path)
    digest = _changed(service, project, path)["sha256"]
    _save(service, project, path, expected_sha256=f"  {digest.upper()} ")
    assert "Организацию" not in path.read_text(encoding="utf-8-sig")
    _rename(service, project, "Дальше")
    _save(service, project, path)


def test_expected_hash_of_older_version_is_refused(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    first = _external_edit(path)
    path.write_bytes(path.read_bytes() + b"\n")
    payload = _changed(service, project, path, expected_sha256=first)
    assert payload["sha256"] == _sha(path) != first


def test_expected_hash_guards_unseen_file(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    other = service.workspace.root / "other.xml"
    other.write_bytes(b"one")
    digest = _sha(other)
    other.write_bytes(b"two")
    _changed(service, project, other, expected_sha256=digest)


@pytest.mark.parametrize("overwrite", [True, False])
def test_expected_hash_of_deleted_file(tmp_path: Path, overwrite: bool) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    digest = _sha(path)
    path.unlink()
    payload = _changed(service, project, path, expected_sha256=digest, overwrite=overwrite)
    assert payload["sha256"] is None and payload["modified_at"] is None
    assert not path.exists()
    # Без хеша — обычная запись нового файла.
    _save(service, project, path, overwrite=False)


def test_expected_hash_does_not_replace_overwrite(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    before = path.read_bytes()
    with pytest.raises(Kd2Error, match="уже существует") as caught:
        _save(service, project, path, overwrite=False, expected_sha256=_sha(path))
    assert not isinstance(caught.value, FileChangedError)
    assert path.read_bytes() == before


@pytest.mark.parametrize("value", ["abc", "g" * 64, "a" * 63, "a" * 65, "sha256:" + "a" * 64])
def test_expected_hash_format(tmp_path: Path, value: str) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    with pytest.raises(ValueError, match="expected_sha256") as caught:
        _save(service, project, path, expected_sha256=value)
    assert error_payload(caught.value, service)["code"] == "invalid_argument"


def test_expected_hash_empty_is_not_a_confirmation(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    _external_edit(path)
    _changed(service, project, path, expected_sha256="")


# --- Признак изменения файла ---------------------------------------------------------------------


def test_source_changed_is_false_after_own_save(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    project = _open(service, path)
    _rename(service, project, "Своя")
    _save(service, project, path)
    again = service.rules_open(str(path))
    assert again["reused"] is True and again["source_changed"] is False
    # Сохранение в другой файл исходного не касается.
    _save(service, project, "copy.xml")
    assert service.rules_open(str(path))["source_changed"] is False


def test_source_changed_sees_same_size_and_time(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    _open(service, path)
    _external_edit(path)
    assert service.rules_open(str(path))["source_changed"] is True


def test_source_changed_ignores_time(tmp_path: Path) -> None:
    service = _service(tmp_path)
    path = _rules(tmp_path / "ws")
    _open(service, path)
    os.utime(path, (1, 1))
    assert service.rules_open(str(path))["source_changed"] is False


@pytest.mark.parametrize("own", [True, False])
def test_source_changed_in_registration_retarget(tmp_path: Path, own: bool) -> None:
    """Перенос регистрации: своё сохранение не мешает, чужая правка того же размера — отказ."""
    service, arguments = retarget_setup(tmp_path)
    path = tmp_path / "RegistrationRules.xml"
    service.settings.rules_dirs = {"demo": tmp_path}
    os.utime(path, (1, 1))
    _save(service, arguments["project_id"], path)
    assert service.rules_open(str(path))["source_changed"] is False
    if own:
        assert service.registration_retarget(**arguments)["status"] == "ready"
        return
    stat = path.stat()
    path.write_bytes(path.read_bytes().replace(b"OldFlag", b"OldFlab"))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    with pytest.raises(Kd2Error) as caught:
        service.registration_retarget(**arguments)
    assert error_payload(caught.value, service)["code"] == "registration.stale"


# --- Служебные папки -----------------------------------------------------------------------------


@pytest.mark.parametrize("folder", [".projects", ".history"])
@pytest.mark.parametrize(
    "shape",
    ["{}/x.xml", "sub/../{}/a/x.xml", "{}/../{}/x.xml", "ABSOLUTE", "UPPER", "DOT", "STREAM"],
)
def test_service_folders_refuse_save(tmp_path: Path, folder: str, shape: str) -> None:
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    root = service.workspace.root
    path = {
        "ABSOLUTE": str(root / folder / "x.xml"),
        "UPPER": f"{folder.upper()}/x.xml",
        "DOT": f"{folder}./x.xml",
        "STREAM": f"{folder}::$INDEX_ALLOCATION/x.xml",
    }.get(shape, shape.format(folder, folder))
    before = sorted(root.rglob("*"))
    for overwrite in (False, True):
        with pytest.raises(WorkspacePathError) as caught:
            _save(service, project, path, overwrite=overwrite)
        payload = error_payload(caught.value, service)
        assert payload["code"] == "path_outside_workspace"
        assert folder in payload["message"]
    assert sorted(root.rglob("*")) == before


def test_service_folders_refuse_save_through_link(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    link_folder(service.workspace.root / "link", service.workspace.root / ".projects")
    with pytest.raises(WorkspacePathError):
        _save(service, project, "link/x.xml")
    assert not (service.workspace.root / ".projects" / "x.xml").exists()


def test_service_folders_refuse_other_name_of_the_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Короткое имя Windows (`HISTOR~1`) в контейнере остаётся как есть: узнаёт `samefile`."""
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    real = os.path.samefile

    def samefile(left: Any, right: Any) -> bool:
        if Path(right).name == "HISTOR~1":
            return Path(left).name == ".history"
        return real(left, right)

    monkeypatch.setattr("kd_rules_mcp.authoring.workspace.os.path.samefile", samefile)
    with pytest.raises(WorkspacePathError):
        _save(service, project, "HISTOR~1/x.xml")


def test_service_folders_names_allowed_deeper(tmp_path: Path) -> None:
    """Служебная только папка в корне: `.history` внутри папки задачи — обычная."""
    service = _service(tmp_path)
    project = _open(service, _rules(tmp_path / "src"))
    _save(service, project, "task/.history/x.xml")
    _save(service, project, ".historyx/x.xml")
