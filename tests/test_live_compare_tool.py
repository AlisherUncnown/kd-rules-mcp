"""`live_data_compare` целиком: подставные базы, отказы до сети, отчёт и границы ответа."""

import json
from pathlib import Path

import pytest
import yaml

from kd_rules_mcp.errors import LiveBaseRefusedError, LiveStageError
from kd_rules_mcp.live.response import literal
from kd_rules_mcp.service import Kd2Service, Settings

RULES = Path(__file__).parent / "data" / "exchange_rules.xml"
QUERY = "ВЫБРАТЬ Т.Код КАК К, Т.Имя КАК И ИЗ Справочник.А КАК Т"


class Database:
    """Отвечает заготовленными строками и помнит код, который ей послали."""

    def __init__(self, *rows, columns=("К", "И")):
        self.rows, self.columns, self.codes = rows, columns, []

    def execute(self, code: str) -> str:
        assert not any(mark in code for mark in ("\r", "\n", "//"))
        self.codes.append(code)
        return "OK " + json.dumps(
            {
                "columns": list(self.columns),
                "count": len(self.rows),
                "rows": [list(row) for row in self.rows],
                "types": [],
                "refs": {},
                "read_at": "2026-12-22T10:00:00",
            },
            ensure_ascii=False,
        )


@pytest.fixture
def service(tmp_path: Path):
    projects, folders = {}, {}
    for name in ("bp", "do"):
        folder = folders[name] = tmp_path / name
        folder.mkdir()
        (folder / ".dev.env").write_text("IB_USER=agent\nIB_PASSWORD=test-only\n", encoding="utf-8")
        (folder / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"data": {"url": f"http://unused/{name}"}}}), encoding="utf-8"
        )
        base = {
            "role": "песочница",
            "configuration": "full",
            "connection": f'Srvr="server";Ref="{name}";',
            "data_mcp": "data",
            "dev_env": ".dev.env",
        }
        projects[name] = {
            "name": name,
            "mcp_config": ".mcp.json",
            "configurations": {"full": {"dump": "main"}},
            "bases": {"dev": base, "prod": {**base, "role": "боевая"}},
        }
    path = tmp_path / "projects.yaml"
    path.write_text(yaml.safe_dump({"projects": projects}, allow_unicode=True), encoding="utf-8")
    return Kd2Service(
        Settings(
            projects_file=path,
            project_dirs=folders,
            cache_dir=tmp_path / "cache",
            workspace=tmp_path / "workspace",
        )
    )


def connect(service, source: Database, target: Database) -> None:
    service.live_access_factory = lambda access: source if "/bp" in access.url else target


def test_differences_report_and_limits(service):
    long = "s" + "я" * 500
    source = Database(["s1", long], ["s2", "sа"], ["s3", "sа"])
    target = Database(["s1", "sа"])
    connect(service, source, target)
    result = service.live_data_compare("bp.dev", "do.dev", QUERY, QUERY, ["К"], limit=1)
    assert result["status"] == "OK" and result["verdict"] == "differences"
    assert result["only_source"] == {"items": [{"К": "2"}], "total": 2, "has_more": True}
    assert len(result["rows"]["items"][0]["fields"]["И"]["source"]) == 201
    report = json.loads(Path(result["report_path"]).read_text(encoding="utf-8"))
    assert report["only_source"] == [{"К": "2"}, {"К": "3"}]
    assert len(report["rows"][0]["fields"]["И"]["source"]) == 500
    assert [stage["stage"] for stage in result["stages"]] == ["ИСТОЧНИК", "ПРИЕМНИК", "СВЕРКА"]


def test_parameters_go_only_to_their_query(service):
    source, target = Database(["s1", "sа"]), Database(["s1", "sа"])
    connect(service, source, target)
    result = service.live_data_compare(
        "bp.dev", "do.dev", QUERY + " ГДЕ Т.Д > &Начало", QUERY, ["К"], params={"начало": 5}
    )
    assert result["verdict"] == "match"
    assert "З.УстановитьПараметр" in source.codes[0]
    assert "З.УстановитьПараметр" not in target.codes[0]


@pytest.mark.parametrize(
    ("query", "verdict"),
    [
        ("ВЫБРАТЬ ПЕРВЫЕ 5 Т.Код КАК К, Т.Имя КАК И ИЗ Справочник.А КАК Т", "uncertain"),
        (QUERY + " ГДЕ Т.Код В (ВЫБРАТЬ ПЕРВЫЕ 1 Т.Код ИЗ Справочник.А КАК Т)", "uncertain"),
        (
            "ВЫБРАТЬ Т.К КАК К, Т.И КАК И ИЗ (ВЫБРАТЬ ПЕРВЫЕ 9 А.Код КАК К, А.Имя КАК И "
            "ИЗ Справочник.А КАК А) КАК Т",
            "uncertain",
        ),
        (QUERY + ' ГДЕ Т.Имя <> "ПЕРВЫЕ"', "match"),
    ],
)
def test_partial_selection_is_not_proof(service, query, verdict):
    connect(service, Database(["s1", "sа"]), Database(["s1", "sа"]))
    assert service.live_data_compare("bp.dev", "do.dev", query, QUERY, ["К"])["verdict"] == verdict


@pytest.mark.parametrize(
    ("arguments", "text"),
    [
        ({"source_query": QUERY}, "target_query"),
        ({"source_query": QUERY, "target_query": QUERY}, "нужен key"),
        ({"source_query": QUERY, "target_query": QUERY + " ГДЕ &А", "key": ["К"]}, "параметров"),
        (
            {"source_query": QUERY, "target_query": QUERY, "key": ["К"], "params": {"А": 1}},
            "ни в одном запросе",
        ),
        ({"source_query": QUERY, "target_query": QUERY, "key": ["К", "к"]}, "повторяются"),
        ({"rules_id": "x"}, "вместе"),
        ({"rules_id": "x", "pko": "y", "source_query": QUERY}, "либо"),
        (
            {"source_query": QUERY, "target_query": QUERY, "key": ["К"], "source_where": "1"},
            "только с rules_id",
        ),
        ({"max_rows": 20_001}, "max_rows"),
        ({"limit": 0}, "limit"),
    ],
)
def test_bad_arguments_are_refused_before_network(service, arguments, text):
    source, target = Database(), Database()
    connect(service, source, target)
    with pytest.raises(ValueError, match=text):
        service.live_data_compare("bp.dev", "do.dev", **arguments)
    assert not source.codes and not target.codes


@pytest.mark.parametrize(("left", "right"), [("bp.prod", "do.dev"), ("bp.dev", "bp.dev")])
def test_production_and_same_base_are_refused(service, left, right):
    source = Database()
    connect(service, source, source)
    with pytest.raises(LiveBaseRefusedError):
        service.live_data_compare(left, right, QUERY, QUERY, ["К"])
    assert not source.codes


def test_failed_side_is_an_error_not_a_verdict(service):
    class Broken(Database):
        def execute(self, code: str) -> str:
            return "ОШИБКА Поле не найдено"

    connect(service, Database(["s1", "sа"]), Broken())
    with pytest.raises(LiveStageError) as caught:
        service.live_data_compare("bp.dev", "do.dev", QUERY, QUERY, ["К"])
    assert "verdict" not in caught.value.details


def test_rule_without_comparable_properties_is_not_match(service, tmp_path):
    """Сверена только ссылка: «совпало» умолчало бы о единственном свойстве с обработчиком."""
    path = tmp_path / "workspace" / "only_handler.xml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        """<ПравилаОбмена><ВерсияФормата>2.01</ВерсияФормата><Источник>А</Источник>
<Приемник>Б</Приемник><ПравилаКонвертацииОбъектов><Правило><Код>П</Код>
<СинхронизироватьПоИдентификатору>true</СинхронизироватьПоИдентификатору>
<Источник>СправочникСсылка.А</Источник><Приемник>СправочникСсылка.Б</Приемник>
<Свойства><Свойство><Источник Имя="Имя" Вид="Реквизит"/><Приемник Имя="Имя" Вид="Реквизит"/>
<ПриВыгрузке>Значение = 1;</ПриВыгрузке></Свойство></Свойства></Правило>
</ПравилаКонвертацииОбъектов></ПравилаОбмена>""",
        encoding="utf-8",
    )
    project = service.rules_open(str(path))["project_id"]
    ref = "aaaaaaaa-0000-0000-0000-000000000000"
    side = Database([f"i{ref}"], columns=("Ссылка",))
    connect(service, side, side)
    result = service.live_data_compare("bp.dev", "do.dev", rules_id=project, pko="П")
    assert result["verdict"] == "uncertain" and result["fields"] == []
    assert result["skipped"] == [{"property": "Имя", "reason": "handler"}]


def test_foreign_object_with_same_code_is_not_match(service):
    """Ключ — ИНН вместо ссылки: свой объект приёмника с тем же ИНН не сходит за пришедший."""
    project = service.rules_open(str(RULES))["project_id"]
    one, two = (f"i{digit * 8}-0000-0000-0000-000000000000" for digit in "ab")
    source = Database([one, "s77"], columns=("Ссылка", "ИНН"))
    connect(service, source, Database([two, "s77"], columns=("Ссылка", "ИНН")))
    result = service.live_data_compare(
        "bp.dev", "do.dev", key=["ИНН"], rules_id=project, pko="Организации"
    )
    assert result["fields"] == ["Ссылка"] and result["verdict"] == "differences"


def test_by_rules_returns_queries(service):
    project = service.rules_open(str(RULES))["project_id"]
    ref = "aaaaaaaa-0000-0000-0000-000000000000"
    source = Database([f"i{ref}", "s77"], columns=("Ссылка", "ИНН"))
    target = Database([f"i{ref}", "s"], columns=("Ссылка", "ИНН"))
    connect(service, source, target)
    result = service.live_data_compare("bp.dev", "do.dev", rules_id=project, pko="Организации")
    assert result["key"] == ["Ссылка"] and result["fields"] == ["ИНН"]
    assert result["by_field"] == {"ИНН": {"different": 1, "uncertain": 0}}
    assert literal(result["queries"]["source"]) in source.codes[0]
    assert result["skipped"] == [] and result["verdict"] == "differences"
