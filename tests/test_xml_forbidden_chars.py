"""Символы, запрещённые в XML 1.0: отказ писателя, правок и сборки правил регистрации."""

import re
from pathlib import Path

import pytest

from kd_rules_mcp.authoring import registration_retarget
from kd_rules_mcp.errors import (
    InvalidRegistrationNameError,
    Kd2Error,
    RuleEditError,
    RulesFormatError,
)
from kd_rules_mcp.kd2.model import ExchangeRules, RegistrationRules
from kd_rules_mcp.kd2.rules_io import dump_rules, load_rules
from kd_rules_mcp.kd2.xmlstyle import forbidden_character
from kd_rules_mcp.service import Kd2Service, Settings

DATA = Path(__file__).parent / "data"
DUMP = DATA / "registration" / "dump"
FORBIDDEN = ["\x01", "\x0b", "\uffff", "\ud800"]
HANDLER = "ПередВыгрузкой"


def _service(tmp_path: Path) -> Kd2Service:
    return Kd2Service(Settings(cache_dir=tmp_path / "cache", workspace=tmp_path / "workspace"))


def _open(service: Kd2Service) -> str:
    return service.rules_open(str(DATA / "exchange_rules.xml"))["project_id"]


def _exchange(service: Kd2Service, project: str) -> ExchangeRules:
    document = service.workspace.get(project).document
    assert isinstance(document, ExchangeRules)
    return document


def _snapshot(tmp_path: Path, project: str) -> bytes:
    return (tmp_path / "workspace" / ".projects" / project / "rules.xml").read_bytes()


def _state(service: Kd2Service, tmp_path: Path, project: str) -> tuple[object, ...]:
    return (
        dump_rules(_exchange(service, project)),
        _snapshot(tmp_path, project),
        service.rules_projects(),
    )


# --- Писатель ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "place"),
    [
        ("А\n Б\x01", (1, 2, 3)),
        ("А\r\nБ\r\x1f", (0x1F, 3, 1)),
        ("\ufffe", (0xFFFE, 1, 1)),
        ("аб\udfff\x01", (0xDFFF, 1, 3)),
    ],
)
def test_writer_finds_first_forbidden_character(text: str, place: tuple[int, int, int]) -> None:
    found = forbidden_character(text)
    assert found is not None
    assert (found.code, found.line, found.column) == place


def test_writer_accepts_every_allowed_boundary() -> None:
    allowed = "\t\n\r \x7f\x85\ud7ff\ue000\ufffd\U00010000\U0010ffff"
    assert forbidden_character(allowed) is None


@pytest.mark.parametrize("char", FORBIDDEN)
def test_writer_refuses_and_keeps_file_and_snapshot(tmp_path: Path, char: str) -> None:
    """Символ попал в модель мимо правок: файл, снимок и каталоги прежние."""
    service = _service(tmp_path)
    project = _open(service)
    saved = service.workspace.save(project, "rules.xml").path
    before = saved.read_bytes(), _snapshot(tmp_path, project)
    _exchange(service, project).pko()[0].values[HANDLER] = f"А = 1;{char}"
    message = rf"тег «{HANDLER}».*U\+{ord(char):04X} \(строка 1, позиция 7\)"
    with pytest.raises(RulesFormatError, match=message):
        service.workspace.save(project, "rules.xml", overwrite=True)
    with pytest.raises(RulesFormatError, match=message):
        service.workspace.save(project, "new/rules.xml")
    with pytest.raises(RulesFormatError, match=message):
        service.workspace.snapshot(project)
    assert (saved.read_bytes(), _snapshot(tmp_path, project)) == before
    assert not (tmp_path / "workspace" / "new").exists()


def test_writer_names_attribute_and_text_between_elements() -> None:
    rules = load_rules(DATA / "exchange_rules.xml")
    assert isinstance(rules, ExchangeRules)
    node = rules.pko()[0]
    node.leading_text = "//bt\x02"
    with pytest.raises(RulesFormatError, match=r"текст между элементами.*U\+0002"):
        dump_rules(rules)
    node.leading_text = None
    node.attrs["Отключить"] = "\x03"
    with pytest.raises(RulesFormatError, match=r"атрибут «Отключить».*U\+0003"):
        dump_rules(rules)


def test_writer_failure_leaves_no_project_without_snapshot(tmp_path: Path) -> None:
    service = _service(tmp_path)
    rules = load_rules(DATA / "exchange_rules.xml")
    assert isinstance(rules, ExchangeRules)
    rules.pko()[0].values[HANDLER] = "\x01"
    with pytest.raises(RulesFormatError):
        service.workspace.add(rules, "broken", label="broken")
    assert service.workspace.ids() == []
    assert not (tmp_path / "workspace" / ".projects" / "broken").exists()


# --- Правки ------------------------------------------------------------------------------------


def test_edit_error_names_rule_field_and_place(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project = _open(service)
    code = _exchange(service, project).pko()[0].code
    before = _state(service, tmp_path, project)
    with pytest.raises(RuleEditError) as caught:
        service.rule_update(project, "pko", code, fields={HANDLER: "А = 1;\nБ \x01= 2;"})
    text = str(caught.value)
    for part in (f"ПКО «{code}»", f"поле «{HANDLER}»", "U+0001", "строка 2", "позиция 3"):
        assert part in text
    assert "\x01" not in text
    assert _state(service, tmp_path, project) == before
    service.rule_update(project, "pko", code, fields={HANDLER: "А = 1;"})
    assert _exchange(service, project).pko()[0].get(HANDLER) == "А = 1;"


@pytest.mark.parametrize("char", FORBIDDEN)
def test_edit_refuses_every_kind_of_input(tmp_path: Path, char: str) -> None:
    service = _service(tmp_path)
    project = _open(service)
    pko = _exchange(service, project).pko()[0]
    container = pko.child("Свойства")
    assert container is not None
    before = _state(service, tmp_path, project)
    bad = f"Имя{char}"
    calls = [
        lambda: service.rule_create(project, "pko", bad),
        lambda: service.rule_create(project, "pko", "Новое", fields={"Наименование": bad}),
        lambda: service.rule_create(project, "algorithm", bad, fields={"Текст": "А = 1;"}),
        lambda: service.rule_create(project, "pks", bad, owner=pko.code),
        lambda: service.rule_create(
            project, "pks", "Новое", owner=pko.code, fields={"Источник": {"Имя": bad}}
        ),
        lambda: service.rule_create(project, "pkz", bad, owner=pko.code),
        lambda: service.rule_update(
            project, "conversion", "", fields={"ПередЗагрузкойДанных": bad}
        ),
    ]
    for call in calls:
        with pytest.raises(RuleEditError, match=rf"U\+{ord(char):04X} \(строка 1, позиция 4\)"):
            call()
    assert _state(service, tmp_path, project) == before


@pytest.mark.parametrize("mode", ["preview", "apply"])
def test_edit_batches_are_refused_whole(tmp_path: Path, mode: str) -> None:
    service = _service(tmp_path)
    service.structure_load_xml("registration", str(DUMP))
    project = _open(service)
    codes = [rule.code for rule in _exchange(service, project).pko()]
    before = _state(service, tmp_path, project)
    sides = ("registration", "registration")
    pair = {"source": "Справочник.Контрагенты", "target": "Справочник.Контрагенты"}
    with pytest.raises(RuleEditError, match=r"поле «Наименование».*U\+0001"):
        service.rule_update_many(project, "pko", {"Наименование": "А\x01"}, keys=codes, mode=mode)
    with pytest.raises(RuleEditError, match=r"U\+0001"):
        service.pko_create_many(project, *sides, pairs=[pair], fields={HANDLER: "\x01"}, mode=mode)
    with pytest.raises(RuleEditError, match=r"адрес.*U\+0001"):
        service.pko_create_many(project, *sides, pairs=[{**pair, "code": "К\x01"}], mode=mode)
    assert _state(service, tmp_path, project) == before


def test_edit_pko_from_candidates_is_refused(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.structure_load_xml("registration", str(DUMP))
    project = _open(service)
    before = _state(service, tmp_path, project)
    name = "Справочник.Контрагенты"
    for code, fields in (("К\x01", None), ("К", {HANDLER: "\x01"})):
        with pytest.raises(RuleEditError, match=r"U\+0001"):
            service.pko_create_from_candidates(
                project, code, "registration", "registration", name, name, fields
            )
    assert _state(service, tmp_path, project) == before


# --- Правила регистрации -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "item",
    [
        {"comment": "Первая строка\n\x01"},
        {"object_filters": [{"object_property": "ИНН", "constant_value": "7\x0b"}]},
        {"name": "Контрагенты\x01"},
    ],
)
def test_registration_build_is_refused(tmp_path: Path, item: dict) -> None:
    service = _service(tmp_path)
    service.structure_load_xml("registration", str(DUMP))
    name = "Справочник.Контрагенты"
    with pytest.raises(RuleEditError, match=r"Контрагенты.*поле «.*U\+000[1B]"):
        service.registration_build("registration", "Обмен", None, [{"metadata_name": name, **item}])
    assert service.rules_projects()["projects"] == []
    service.registration_build(
        "registration", "Обмен", None, [{"metadata_name": name}], project_id="reg"
    )
    document = service.workspace.get("reg").document
    assert isinstance(document, RegistrationRules)
    before = dump_rules(document), _snapshot(tmp_path, "reg")
    with pytest.raises(RuleEditError, match=r"U\+000[1B]"):
        service.registration_build(
            "registration", "Обмен", None, [{"metadata_name": name, **item}], project_id="reg"
        )
    assert (dump_rules(document), _snapshot(tmp_path, "reg")) == before


def test_registration_retarget_names_are_refused() -> None:
    rules = load_rules(DATA / "registration_rules.xml")
    with pytest.raises(InvalidRegistrationNameError):
        registration_retarget.retarget_registration(rules, plan_name="План\x01", node_properties={})


# --- Сервис ------------------------------------------------------------------------------------


@pytest.mark.parametrize("char", FORBIDDEN)
def test_service_save_and_restart_after_refusal(tmp_path: Path, char: str) -> None:
    """Проба 17.12.2026: раньше правка проходила, а файл и снимок не читались."""
    service = _service(tmp_path)
    project = _open(service)
    code = _exchange(service, project).pko()[0].code
    with pytest.raises(Kd2Error, match=re.escape(f"U+{ord(char):04X}")):
        service.rule_update(project, "pko", code, fields={HANDLER: f"А{char}"})
    saved = service.rules_save(project, "out.xml", False, acknowledge_errors=True)
    load_rules(Path(saved["path"]))
    restarted = _service(tmp_path)
    assert restarted.rules_get(project, "pko", code, "", 10)


def test_service_allowed_characters_round_trip(tmp_path: Path) -> None:
    service = _service(tmp_path)
    project = _open(service)
    code = _exchange(service, project).pko()[0].code
    text = 'Если А < 1 Тогда\n\tБ = "\U0001f600 & >";\nКонецЕсли;'
    service.rule_update(project, "pko", code, fields={HANDLER: text})
    saved = service.rules_save(project, "out.xml", False, acknowledge_errors=True)
    for path in (Path(saved["path"]), tmp_path / "workspace/.projects" / project / "rules.xml"):
        rules = load_rules(path)
        assert isinstance(rules, ExchangeRules)
        assert str(rules.pko()[0].get(HANDLER)).replace("\r\n", "\n") == text
