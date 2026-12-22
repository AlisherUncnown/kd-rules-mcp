"""Проверка правил после обновления конфигурации (`rules_upgrade_check`)."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path

import pytest

from kd_rules_mcp.kd2.rules_io import load_exchange_rules, load_registration_rules
from kd_rules_mcp.service import Kd2Service, Settings
from kd_rules_mcp.service.upgrade import _summary
from kd_rules_mcp.structures.queries import NotFound, compare_structures, find_object
from kd_rules_mcp.validation import upgrade as upgrade_mod
from kd_rules_mcp.validation.handlers import EVENT_AREAS
from kd_rules_mcp.validation.report import Issue, Level, ValidationReport
from kd_rules_mcp.validation.structure import check_structures
from kd_rules_mcp.validation.upgrade import (
    EVENT_SIDES,
    SideReader,
    annotate_gone,
    diff_reports,
    parse_structure_key,
)
from tests.sqlite_structure import StructureBuilder

DATA = Path(__file__).parent / "data"
MD83 = DATA / "md83exp_small.xml"
DUMP = DATA / "xmldump"
PKO_CATALOG = "СправочникСсылка.Валюты"


def _readers(sides: dict[str, sqlite3.Connection | None]) -> dict[str, SideReader | None]:
    return {side: None if conn is None else SideReader(conn) for side, conn in sides.items()}


def affected_rules(document, diffs, old, new, warnings) -> list:
    return upgrade_mod.affected_rules(document, diffs, _readers(old), _readers(new), warnings)


def find_mentions(document, diffs, old, new, warnings) -> list:
    return upgrade_mod.find_mentions(document, diffs, _readers(old), _readers(new), warnings)


def _service(tmp_path: Path) -> Kd2Service:
    return Kd2Service(Settings(cache_dir=tmp_path / "cache", workspace=tmp_path / "workspace"))


def _rules_xml(body: str, extra: str = "", head: str = "") -> bytes:
    return f"""<ПравилаОбмена>
<ВерсияФормата>2.01</ВерсияФормата>
{head}
<Источник>Источник</Источник>
<Приемник>Приемник</Приемник>
<ПравилаКонвертацииОбъектов>{body}</ПравилаКонвертацииОбъектов>
{extra}
</ПравилаОбмена>""".encode()


def _pko(
    code: str, source: str, target: str, body: str = "", values: str = "", handlers: str = ""
) -> str:
    return (
        f"<Правило><Код>{code}</Код><Источник>{source}</Источник><Приемник>{target}</Приемник>"
        f"<Свойства>{body}</Свойства><Значения>{values}</Значения>{handlers}</Правило>"
    )


def _pks(source: str, target: str, extra: str = "") -> str:
    return (
        f'<Свойство><Источник Имя="{source}" Вид="Реквизит"/>'
        f'<Приемник Имя="{target}" Вид="Реквизит"/>{extra}</Свойство>'
    )


def _write_rules(path: Path, xml: bytes) -> Path:
    path.write_bytes(xml)
    return path


def _load_md83(service: Kd2Service, structure_id: str) -> None:
    service.structure_load_md83exp(structure_id, str(MD83))


def _clone_structure(service: Kd2Service, source_id: str, dest_id: str) -> Path:
    dest = service.store.path(dest_id)
    shutil.copy(service.store.path(source_id), dest)
    return dest


def _exec(path: Path, sql: str, params: tuple[object, ...] = ()) -> None:
    with sqlite3.connect(path) as conn:
        conn.execute(sql, params)
        conn.commit()


def _bump_version(path: Path, version: str = "1.0.0.2") -> None:
    _exec(path, "UPDATE meta SET value=? WHERE key='config_version'", (version,))


def _open_built(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def _catalog_pair(tmp_path: Path) -> tuple[sqlite3.Connection, sqlite3.Connection]:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add(
        "Справочник",
        "Валюты",
        (
            ("Реквизит", "Код", "", "Строка", ()),
            ("Реквизит", "Наименование", "", "Строка", ()),
            (
                "ТабличнаяЧасть",
                "Курсы",
                "",
                "",
                (("Реквизит", "Курс", "", "Число", ()),),
            ),
        ),
    )
    old_b.add("Справочник", "ВалютыСчета", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.add("Справочник", "Лишний", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add(
        "Справочник",
        "Валюты",
        (
            ("Реквизит", "Наименование", "", "Строка", ()),
            (
                "ТабличнаяЧасть",
                "Курсы",
                "",
                "",
                (("Реквизит", "Дата", "", "Дата", ()),),
            ),
            ("Реквизит", "ПолноеИмя", "", "Строка", ()),
        ),
    )
    new_b.add("Справочник", "ВалютыСчета", (("Реквизит", "Код", "", "Строка", ()),))
    new_b.add("Справочник", "Лишний", (("Реквизит", "Имя", "", "Строка", ()),))
    new_b.conn.commit()
    return _open_built(tmp_path / "old.sqlite"), _open_built(tmp_path / "new.sqlite")


def test_diff_same() -> None:
    old = ValidationReport()
    new = ValidationReport()
    issue = Issue(Level.WARNING, "structure.pks_target", "ПКО «Валюты»", "нет свойства")
    old.issues.append(issue)
    new.issues.append(issue)
    result = diff_reports(old, new)
    assert result.same == [issue.to_dict()]
    assert result.new == []
    assert result.changed == []
    assert result.gone == []


def test_diff_changed_text(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Перечисление", "Виды", values=(("Приход", ""), ("Расход", "")))
    old_b.conn.execute("UPDATE objects SET type_name='ПеречислениеСсылка.Виды' WHERE name='Виды'")
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Перечисление", "Виды", values=(("Приход", ""), ("Расход", ""), ("Возврат", "")))
    new_b.conn.execute("UPDATE objects SET type_name='ПеречислениеСсылка.Виды' WHERE name='Виды'")
    new_b.conn.commit()
    xml = _rules_xml(
        _pko(
            "Виды",
            "ПеречислениеСсылка.Виды",
            "ПеречислениеСсылка.Виды",
            values="<Значение><Источник>Приход</Источник><Приемник>Приход</Приемник></Значение>",
        )
    )
    rules = load_exchange_rules(xml)
    old = check_structures(rules, _open_built(tmp_path / "old.sqlite"), None)
    new = check_structures(rules, _open_built(tmp_path / "new.sqlite"), None)
    old_issue = next(item for item in old.issues if item.check == "structure.pkz_coverage")
    new_issue = next(item for item in new.issues if item.check == "structure.pkz_coverage")
    assert old_issue.message != new_issue.message
    assert "Расход" in old_issue.message
    assert "Возврат" in new_issue.message
    result = diff_reports(old, new)
    changed = [row for row in result.changed if row["check"] == "structure.pkz_coverage"]
    assert len(changed) == 1
    assert changed[0]["old_message"] == old_issue.message
    assert changed[0]["new_message"] == new_issue.message
    assert all(row["check"] != "structure.pkz_coverage" for row in result.same)


def test_diff_repeated_key() -> None:
    first = Issue(Level.WARNING, "structure.pks_type", "ПКО «А» / ПКС Код", "старое")
    extra = Issue(Level.ERROR, "structure.pks_type", "ПКО «А» / ПКС Код", "новое")
    for old_issues, new_issues in (
        ([first], [first, extra]),
        ([first], [extra, first]),
    ):
        old = ValidationReport(issues=list(old_issues))
        new = ValidationReport(issues=list(new_issues))
        result = diff_reports(old, new)
        assert result.same == [first.to_dict()]
        assert result.new == [extra.to_dict()]
        assert result.changed == []


def test_diff_new_issue_not_hidden_by_count_or_key() -> None:
    old = ValidationReport(
        issues=[Issue(Level.WARNING, "structure.pko_missing", "ПКО «А» / ПКС Поле", "типы: А")]
    )
    new = ValidationReport(
        issues=[Issue(Level.WARNING, "structure.pko_missing", "ПКО «А» / ПКС Поле", "типы: А, Б")]
    )
    result = diff_reports(old, new)
    assert result.same == []
    assert len(result.changed) == 1
    assert result.changed[0]["old_message"] == "типы: А"
    assert result.changed[0]["new_message"] == "типы: А, Б"


def test_diff_skipped_old_run() -> None:
    old = ValidationReport()
    old.skip("structure.pkz_coverage", "нет структуры источника")
    new = ValidationReport(
        issues=[
            Issue(
                Level.WARNING,
                "structure.pkz_coverage",
                "ПКО «Виды»",
                "Значения без ПКЗ: Расход",
            )
        ]
    )
    result = diff_reports(old, new)
    assert result.skipped == [
        {
            "check": "structure.pkz_coverage",
            "reason": "нет структуры источника",
            "run": "old",
        }
    ]
    assert result.new[0]["check"] == "structure.pkz_coverage"


def test_diff_skipped_new_run() -> None:
    old = ValidationReport(
        issues=[
            Issue(
                Level.WARNING,
                "structure.pkz_coverage",
                "ПКО «Виды»",
                "Значения без ПКЗ: Расход",
            )
        ]
    )
    new = ValidationReport()
    new.skip("structure.pkz_coverage", "нет структуры источника")
    result = diff_reports(old, new)
    assert result.skipped[0]["run"] == "new"
    assert result.gone[0]["check"] == "structure.pkz_coverage"


def test_diff_skipped_prefix_is_not_tied_to_issues() -> None:
    old = ValidationReport()
    old.skip("structure", "группа не выполнялась")
    new = ValidationReport(
        issues=[Issue(Level.ERROR, "structure.pks_target", "ПКО «А»", "нет свойства")]
    )
    result = diff_reports(old, new)
    assert result.skipped[0]["check"] == "structure"
    assert result.new[0]["check"] == "structure.pks_target"


def test_affected_removed_used(tmp_path: Path) -> None:
    old, new = _catalog_pair(tmp_path)
    xml = _rules_xml(
        _pko(
            "Валюты",
            PKO_CATALOG,
            PKO_CATALOG,
            _pks("Код", "Код")
            + (
                '<Группа><Источник Имя="Курсы" Вид="ТабличнаяЧасть"/>'
                '<Приемник Имя="Курсы" Вид="ТабличнаяЧасть"/>' + _pks("Курс", "Курс") + "</Группа>"
            ),
        )
    )
    rules = load_exchange_rules(xml)
    diff = compare_structures(old, new)
    rows = affected_rules(
        rules,
        {"source": diff, "target": diff},
        {"source": old, "target": old},
        {"source": new, "target": new},
        [],
    )
    source_row = next(
        row for row in rows if row["address"] == "ПКО «Валюты»" and row["side"] == "source"
    )
    removed = {item["path"]: item["used_by"] for item in source_row["removed"]}
    assert removed["Код"] == ["ПКО «Валюты» / ПКС Код"]
    assert removed["Курсы.Курс"] == ["ПКО «Валюты» / ПКС Курсы/Курс"]
    old.close()
    new.close()


def test_affected_changed_unused_last(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add(
        "Справочник",
        "Валюты",
        (
            ("Реквизит", "Код", "", "Строка", ()),
            ("Реквизит", "Комментарий", "", "Строка", ()),
        ),
    )
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add(
        "Справочник",
        "Валюты",
        (
            ("Реквизит", "Код", "", "Строка", ()),
            ("Реквизит", "Комментарий", "", "Число", ()),
        ),
    )
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Код", "Код")))
    rows = affected_rules(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    row = next(item for item in rows if item["side"] == "source")
    unused = next(item for item in row["changed"] if item["path"] == "Комментарий")
    assert unused["used_by"] == []
    old.close()
    new.close()


def test_affected_ignores_foreign_object(tmp_path: Path) -> None:
    old, new = _catalog_pair(tmp_path)
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Наименование", "Наименование")))
    diff = compare_structures(old, new)
    rows = affected_rules(
        load_exchange_rules(xml),
        {"source": diff, "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    assert all(row["object"] != "Справочник.Лишний" for row in rows)
    assert diff.counts()["removed_properties"] >= 1
    old.close()
    new.close()


def test_affected_header_and_tabular_homonyms(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add(
        "Документ",
        "Приход",
        (
            ("Реквизит", "Количество", "", "Число", ()),
            (
                "ТабличнаяЧасть",
                "Товары",
                "",
                "",
                (("Реквизит", "Сумма", "", "Число", ()),),
            ),
            ("НаборДвижений", "Товары", "", "", ()),
        ),
    )
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add(
        "Документ",
        "Приход",
        (
            ("Реквизит", "Количество", "", "Число", ()),
            ("ТабличнаяЧасть", "Товары", "", "", ()),
        ),
    )
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko(
            "Приход",
            "ДокументСсылка.Приход",
            "ДокументСсылка.Приход",
            _pks("Количество", "Количество")
            + (
                '<Группа><Источник Имя="Товары" Вид="ТабличнаяЧасть"/>'
                '<Приемник Имя="Товары" Вид="ТабличнаяЧасть"/>'
                + _pks("Сумма", "Сумма")
                + "</Группа>"
            )
            + (
                '<Группа><Источник Имя="Товары" Вид="НаборДвижений"/>'
                '<Приемник Имя="Товары" Вид="НаборДвижений"/>'
                "</Группа>"
            ),
        )
    )
    rows = affected_rules(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    row = rows[0]
    removed = {(item["path"], item["kind"]): item["used_by"] for item in row["removed"]}
    assert ("Количество", "Реквизит") not in removed
    assert removed[("Товары.Сумма", "Реквизит")]
    assert removed[("Товары", "НаборДвижений")]
    assert ("Товары", "ТабличнаяЧасть") not in removed
    old.close()
    new.close()


def test_affected_qualifier_change(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.conn.execute("UPDATE properties SET string_length=3 WHERE path='Код'")
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    new_b.conn.execute("UPDATE properties SET string_length=9 WHERE path='Код'")
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Код", "Код")))
    rows = affected_rules(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    changed = rows[0]["changed"][0]
    assert changed["path"] == "Код"
    assert changed["old_qualifiers"]["string_length"] == 3
    assert changed["new_qualifiers"]["string_length"] == 9
    old.close()
    new.close()


def test_affected_removed_and_similar_added(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "ВалютыСчета", (("Реквизит", "Код", "", "Строка", ()),))
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Код", "Код")))
    diff = compare_structures(old, new)
    assert "Справочник.Валюты" in diff.removed_objects
    assert "Справочник.ВалютыСчета" in diff.added_objects
    rows = affected_rules(
        load_exchange_rules(xml),
        {"source": diff, "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    assert rows[0]["object_removed"] is True
    assert rows[0]["removed"] == []
    old.close()
    new.close()


def test_affected_list_truncated_with_total(tmp_path: Path) -> None:
    props = tuple(("Реквизит", f"П{index:02d}", "", "Строка", ()) for index in range(21))
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", props)
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Валюты", ())
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG))
    rows = affected_rules(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    assert len(rows[0]["removed"]) == 5
    assert rows[0]["removed_total"] == 21
    assert rows[0]["removed_used_total"] == 0
    old.close()
    new.close()


def test_affected_incomplete_rules_do_not_raise(tmp_path: Path) -> None:
    old, new = _catalog_pair(tmp_path)
    xml = _rules_xml(
        _pko(
            "БезПриемника",
            PKO_CATALOG,
            "",
            "<Свойство><ПередВыгрузкой>Код = 1;</ПередВыгрузкой></Свойство>",
        ),
        extra=(
            "<ПравилаВыгрузкиДанных><Правило><Код>Выборка</Код>"
            "<ОбъектВыборки>СправочникСсылка.Валюты</ОбъектВыборки>"
            "</Правило></ПравилаВыгрузкиДанных>"
        ),
    )
    rows = affected_rules(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    assert any(row["address"] == "ПКО «БезПриемника»" for row in rows)
    old.close()
    new.close()


def test_affected_object_removed_on_one_side(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.conn.commit()
    source_new = StructureBuilder(tmp_path / "source_new.sqlite")
    source_new.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    source_new.conn.commit()
    target_new = StructureBuilder(tmp_path / "target_new.sqlite")
    target_new.add("Справочник", "Другой", ())
    target_new.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    source = _open_built(tmp_path / "source_new.sqlite")
    target = _open_built(tmp_path / "target_new.sqlite")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Код", "Код")))
    rows = affected_rules(
        load_exchange_rules(xml),
        {
            "source": compare_structures(old, source),
            "target": compare_structures(old, target),
        },
        {"source": old, "target": old},
        {"source": source, "target": target},
        [],
    )
    sides = {(row["side"], row["object_removed"]) for row in rows}
    assert ("target", True) in sides
    assert ("source", True) not in sides
    old.close()
    source.close()
    target.close()


def test_mentions_object_in_query(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты")
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Другой")
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        "",
        extra=(
            '<Алгоритмы><Алгоритм Имя="Выгрузка"><Текст>'
            'Запрос.Текст = "ВЫБРАТЬ Справочник.Валюты.Код";'
            "</Текст></Алгоритм></Алгоритмы>"
            '<Запросы><Запрос Имя="ВалютыЗапрос"><Текст>'
            "ВЫБРАТЬ Ссылка ИЗ Справочник.Валюты"
            "</Текст></Запрос></Запросы>"
        ),
    )
    rows = find_mentions(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    names = {(row["address"], row["name"], row["line"]) for row in rows}
    assert ("алгоритм «Выгрузка»", "Справочник.Валюты", 1) in names
    assert ("запрос «ВалютыЗапрос»", "Справочник.Валюты", 1) in names
    old.close()
    new.close()


def test_mentions_property_bound_to_object(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.add("Справочник", "Контрагенты", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Валюты")
    new_b.add("Справочник", "Контрагенты", (("Реквизит", "Код", "", "Строка", ()),))
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko(
            "Валюты",
            PKO_CATALOG,
            PKO_CATALOG,
            handlers="<ПередВыгрузкой>А = Источник.Код;</ПередВыгрузкой>",
        )
        + _pko(
            "Контрагенты",
            "СправочникСсылка.Контрагенты",
            "СправочникСсылка.Контрагенты",
            handlers="<ПередВыгрузкой>А = Источник.Код;</ПередВыгрузкой>",
        )
    )
    rows = find_mentions(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    addresses = {row["address"] for row in rows if row["name"].endswith(".Код")}
    assert "ПКО «Валюты»" in addresses
    assert "ПКО «Контрагенты»" not in addresses
    old.close()
    new.close()


def test_mentions_side(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты")
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Другой")
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    gone = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko(
            "Валюты",
            PKO_CATALOG,
            PKO_CATALOG,
            handlers=(
                "<ПередВыгрузкой>А = Справочники.Валюты;</ПередВыгрузкой>"
                "<ПередЗагрузкой>А = Справочники.Валюты;</ПередЗагрузкой>"
            ),
        ),
        extra=(
            '<Алгоритмы><Алгоритм Имя="Общий"><Текст>А = Справочник.Валюты;'
            "</Текст></Алгоритм></Алгоритмы>"
        ),
    )
    rows = find_mentions(
        load_exchange_rules(xml),
        {"source": compare_structures(old, old), "target": compare_structures(old, gone)},
        {"source": old, "target": old},
        {"source": old, "target": gone},
        [],
    )
    found = {(row["address"], row["event"], row["side"]) for row in rows}
    assert ("ПКО «Валюты»", "ПередВыгрузкой", "source") not in found
    assert ("ПКО «Валюты»", "ПередЗагрузкой", "target") in found
    assert ("алгоритм «Общий»", "Текст", "target") in found
    old.close()
    gone.close()


def test_mentions_case_and_prefix_and_comments(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты")
    old_b.add("Справочник", "ВалютыСчета")
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "ВалютыСчета")
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        "",
        extra=(
            '<Алгоритмы><Алгоритм Имя="Регистр"><Текст>'
            "А = справочники.валюты;\n"
            "// Справочник.Валюты\n"
            'Б = "http://x//Справочник.Валюты";\n'
            "В = Справочник.ВалютыСчета;"
            "</Текст></Алгоритм></Алгоритмы>"
            '<Запросы><Запрос Имя="З"><Текст>ВЫБРАТЬ * ИЗ СПРАВОЧНИК.Валюты'
            "</Текст></Запрос></Запросы>"
        ),
    )
    rows = find_mentions(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    algorithm = [row for row in rows if row["address"] == "алгоритм «Регистр»"]
    assert {row["line"] for row in algorithm} == {1, 3}
    assert all(row["name"] == "Справочник.Валюты" for row in algorithm)
    assert any(row["address"] == "запрос «З»" for row in rows)
    old.close()
    new.close()


def test_mentions_event_sides_cover_event_areas() -> None:
    assert set(EVENT_SIDES) == set(EVENT_AREAS)


def test_parse_structure_key_plan_content() -> None:
    parsed = parse_structure_key(
        "ПланОбмена.Обмен|Состав|ЭлементСоставаПланаОбмена|ДокументСсылка.Заказ"
    )
    assert parsed.object_key == "ПланОбмена.Обмен"
    assert parsed.extra == "ДокументСсылка.Заказ"
    assert parsed.parent_kind == ""


def test_parse_structure_key_parent_kind() -> None:
    """Четвёртая часть ключа обычного свойства — вид родителя, а не тип."""
    parsed = parse_structure_key("Документ.Приход|Товары.Сумма|Реквизит|ТабличнаяЧасть")
    assert (parsed.path, parsed.kind) == ("Товары.Сумма", "Реквизит")
    assert parsed.parent_kind == "ТабличнаяЧасть"
    assert parsed.extra == ""
    plain = parse_structure_key("Документ.Приход|Товары.Сумма|Реквизит")
    assert plain.parent_kind == "" and not plain.is_value


def _prepared_exchange(tmp_path: Path) -> tuple[Kd2Service, str]:
    service = _service(tmp_path)
    _load_md83(service, "src-old")
    _load_md83(service, "tgt-old")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Код", "Код")))
    path = _write_rules(tmp_path / "rules.xml", xml)
    project = service.rules_open(str(path))["project_id"]
    service.rules_validate(project, "src-old", "tgt-old", None, None, 0, 50)
    return service, project


def test_service_target_updated(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    cloned = _clone_structure(service, "tgt-old", "tgt-new")
    _exec(
        cloned,
        "DELETE FROM properties WHERE path='Код' AND object_id=("
        "SELECT id FROM objects WHERE kind='Справочник' AND name='Валюты')",
    )
    _bump_version(cloned)
    result = service.rules_upgrade_check(project, new_target_structure="tgt-new")
    assert result["structures"]["source"]["old"]["id"] == "src-old"
    assert result["structures"]["source"]["new"]["id"] == "src-old"
    assert result["structures"]["target"]["old"]["id"] == "tgt-old"
    assert result["structures"]["target"]["new"]["id"] == "tgt-new"
    assert result["structures"]["target"]["new"]["config_version"] == "1.0.0.2"
    assert result["counts"]["new"] >= 1
    assert any(item["check"] == "structure.pks_target" for item in result["items"])


def test_service_registration_filter_lost(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _load_md83(service, "reg-old")
    cloned = _clone_structure(service, "reg-old", "reg-new")
    _exec(
        cloned,
        "DELETE FROM properties WHERE path='Код' AND object_id=("
        "SELECT id FROM objects WHERE kind='Справочник' AND name='Валюты')",
    )
    _bump_version(cloned)
    xml = """<ПравилаРегистрации>
<ВерсияФормата>2.01</ВерсияФормата>
<ПланОбмена Имя="Обмен">Обмен</ПланОбмена>
<ПравилаРегистрацииОбъектов>
<Правило Валидное="true"><Код>1</Код>
<ОбъектМетаданныхИмя>Справочник.Валюты</ОбъектМетаданныхИмя>
<ОтборПоСвойствамОбъекта>
<ЭлементОтбора><СвойствоОбъекта>Код</СвойствоОбъекта></ЭлементОтбора>
</ОтборПоСвойствамОбъекта>
</Правило>
</ПравилаРегистрацииОбъектов>
</ПравилаРегистрации>""".encode()
    path = tmp_path / "reg.xml"
    path.write_bytes(xml)
    project = service.rules_open(str(path))["project_id"]
    service.rules_validate(project, "reg-old", None, None, None, 0, 50)
    result = service.rules_upgrade_check(project, new_source_structure="reg-new")
    assert any(item["check"] == "registration.object_property" for item in result["items"])


def test_service_refusals(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    with pytest.raises(ValueError, match="new_source_structure"):
        service.rules_upgrade_check(project)
    with pytest.raises(ValueError, match="new_target_structure"):
        service.rules_upgrade_check(project, new_target_structure="tgt-old")
    bare = service.rules_open(str(_write_rules(tmp_path / "bare.xml", _rules_xml(""))))
    with pytest.raises(ValueError, match="target_structure"):
        service.rules_upgrade_check(
            bare["project_id"],
            new_target_structure="tgt-old",
            source_structure="src-old",
        )
    cloned = _clone_structure(service, "tgt-old", "tgt-new")
    _bump_version(cloned)
    with pytest.raises(ValueError, match="section"):
        service.rules_upgrade_check(project, new_target_structure="tgt-new", section="other")
    xml = """<ПравилаРегистрации>
<ВерсияФормата>2.01</ВерсияФормата>
<ПланОбмена Имя="Обмен">Обмен</ПланОбмена>
<ПравилаРегистрацииОбъектов/>
</ПравилаРегистрации>""".encode()
    path = tmp_path / "reg.xml"
    path.write_bytes(xml)
    registration = service.rules_open(str(path))["project_id"]
    with pytest.raises(ValueError, match="new_target_structure"):
        service.rules_upgrade_check(
            registration,
            new_source_structure="src-old",
            new_target_structure="tgt-old",
            source_structure="src-old",
        )


def test_service_leaves_project_untouched(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    cloned = _clone_structure(service, "tgt-old", "tgt-new")
    _bump_version(cloned)
    snapshot = service.workspace.root / ".projects" / project
    before_rules = (snapshot / "rules.xml").read_bytes()
    before_meta = (snapshot / "meta.json").read_bytes()
    before_inputs = service.workspace.get(project).validation_inputs
    modified = service.rules_projects()["projects"][0]["modified"]
    service.rules_upgrade_check(project, new_target_structure="tgt-new")
    assert service.rules_projects()["projects"][0]["modified"] is modified
    assert (snapshot / "rules.xml").read_bytes() == before_rules
    assert (snapshot / "meta.json").read_bytes() == before_meta
    assert service.workspace.get(project).validation_inputs == before_inputs
    saved = service.rules_save(project, "out.xml", False, acknowledge_errors=True)
    assert saved["validation"]["structures"]["source"] == "src-old"
    assert saved["validation"]["structures"]["target"] == "tgt-old"


def test_service_boundary_in_summary(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    cloned = _clone_structure(service, "tgt-old", "tgt-new")
    _bump_version(cloned)
    result = service.rules_upgrade_check(project, new_target_structure="tgt-new")
    assert "вычисленные имена" in result["summary"]
    assert "текстовое совпадение" in result["summary"]
    assert "полей поиска" in result["summary"]
    assert "обработчиках выгрузки" in result["summary"]


def test_service_warns_missing_extensions(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.structure_load_xml("old-ext", str(DUMP / "main"), [str(DUMP / "ext")])
    service.structure_load_xml("new-plain", str(DUMP / "main"))
    xml = _rules_xml(
        _pko(
            "Номенклатура",
            "СправочникСсылка.Номенклатура",
            "СправочникСсылка.Номенклатура",
        )
    )
    project = service.rules_open(str(_write_rules(tmp_path / "n.xml", xml)))["project_id"]
    service.rules_validate(project, "old-ext", "old-ext", None, None, 0, 20)
    _bump_version(service.store.path("new-plain"))
    result = service.rules_upgrade_check(
        project, new_source_structure="new-plain", new_target_structure="new-plain"
    )
    assert any("Расширение" in item for item in result["warnings"])
    assert result["counts"]["structure"]["source"]["removed_objects"] >= 1


def test_service_no_warnings(tmp_path: Path) -> None:
    service = _service(tmp_path)
    service.structure_load_xml("xml-old", str(DUMP / "main"), [str(DUMP / "ext")])
    service.structure_load_xml("xml-new", str(DUMP / "main"), [str(DUMP / "ext")])
    _bump_version(service.store.path("xml-new"))
    xml = _rules_xml(
        _pko(
            "Номенклатура",
            "СправочникСсылка.Номенклатура",
            "СправочникСсылка.Номенклатура",
        )
    )
    project = service.rules_open(str(_write_rules(tmp_path / "n.xml", xml)))["project_id"]
    service.rules_validate(project, "xml-old", "xml-old", None, None, 0, 20)
    result = service.rules_upgrade_check(
        project, new_source_structure="xml-new", new_target_structure="xml-new"
    )
    assert result["warnings"] == []


def test_service_dropped_remembered_structure(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    service.store.path("src-old").unlink()
    with pytest.raises(ValueError, match="source:src-old"):
        service.rules_upgrade_check(project, new_target_structure="tgt-old")


def test_service_level_refused_for_affected(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    cloned = _clone_structure(service, "tgt-old", "tgt-new")
    _bump_version(cloned)
    with pytest.raises(ValueError, match="level"):
        service.rules_upgrade_check(
            project, new_target_structure="tgt-new", section="affected", level="ошибка"
        )


def test_service_summary_skipped_old_run(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _load_md83(service, "src-old")
    xml = _rules_xml(
        _pko(
            "Виды",
            "ПеречислениеСсылка.ВидыОпераций",
            "ПеречислениеСсылка.ВидыОпераций",
            values="<Значение><Источник>Приход</Источник><Приемник>Приход</Приемник></Значение>",
        )
    )
    project = service.rules_open(str(_write_rules(tmp_path / "e.xml", xml)))["project_id"]
    _exec(service.store.path("src-old"), "UPDATE meta SET value='' WHERE key='config_name'")
    service.rules_validate(project, "src-old", "src-old", None, None, 0, 20)
    cloned = _clone_structure(service, "src-old", "src-new")
    _exec(cloned, "UPDATE meta SET value='Тест' WHERE key='config_name'")
    _bump_version(cloned)
    with pytest.raises(ValueError, match="source_structure"):
        bare = service.rules_open(str(_write_rules(tmp_path / "bare.xml", xml)))
        service.rules_validate(bare["project_id"], None, None, None, None, 0, 20)
        service.rules_upgrade_check(bare["project_id"], new_source_structure="src-new")
    result = service.rules_upgrade_check(project, new_source_structure="src-new")
    assert "могли быть и до обновления" in result["summary"]
    assert any(item["run"] == "old" for item in result["skipped"])
    skipped_old = [item["check"] for item in result["skipped"] if item["run"] == "old"]
    assert skipped_old
    assert skipped_old[0] in result["summary"]


def _doc_pair(
    tmp_path: Path, old_props: tuple, new_props: tuple, name: str = "pair"
) -> tuple[sqlite3.Connection, sqlite3.Connection]:
    old_b = StructureBuilder(tmp_path / f"{name}_old.sqlite")
    old_b.add("Документ", "Д", old_props)
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / f"{name}_new.sqlite")
    new_b.add("Документ", "Д", new_props)
    new_b.conn.commit()
    return _open_built(tmp_path / f"{name}_old.sqlite"), _open_built(
        tmp_path / f"{name}_new.sqlite"
    )


def _affected_source(xml: bytes, old: sqlite3.Connection, new: sqlite3.Connection) -> list:
    return affected_rules(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )


def _mentions_source(xml: bytes, old: sqlite3.Connection, new: sqlite3.Connection) -> list:
    return find_mentions(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )


def test_affected_wide_type_is_compact(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Поле", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Валюты", (("Реквизит", "Поле", "", "Строка", ()),))
    new_b.conn.commit()
    old_types = "\n".join(f"СправочникСсылка.Т{index}" for index in range(500))
    new_types = "\n".join(f"СправочникСсылка.Т{index}" for index in range(499))
    for path, types in ((tmp_path / "old.sqlite", old_types), (tmp_path / "new.sqlite", new_types)):
        with sqlite3.connect(path) as conn:
            conn.execute("INSERT INTO type_sets (types) VALUES (?)", (types,))
            set_id = conn.execute("SELECT id FROM type_sets WHERE types=?", (types,)).fetchone()[0]
            conn.execute("UPDATE properties SET type_set_id=? WHERE path='Поле'", (set_id,))
            conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Поле", "Поле")))
    rows = _affected_source(xml, old, new)
    changed = rows[0]["changed"][0]
    assert changed["path"] == "Поле"
    assert "old_types" not in changed
    assert "new_types" not in changed
    assert changed["types_removed"] == ["СправочникСсылка.Т499"]
    assert changed["types_removed_total"] == 1
    assert changed["types_added"] == []
    assert changed["types_added_total"] == 0
    assert len(json.dumps(rows[0], ensure_ascii=False).encode()) < 2048
    same_new = StructureBuilder(tmp_path / "same.sqlite")
    same_new.add("Справочник", "Валюты", (("Реквизит", "Поле", "", "Строка", ()),))
    same_new.conn.commit()
    with sqlite3.connect(tmp_path / "same.sqlite") as conn:
        conn.execute("INSERT INTO type_sets (types) VALUES (?)", (old_types,))
        set_id = conn.execute("SELECT id FROM type_sets WHERE types=?", (old_types,)).fetchone()[0]
        conn.execute("UPDATE properties SET type_set_id=? WHERE path='Поле'", (set_id,))
        conn.commit()
    same = _open_built(tmp_path / "same.sqlite")
    assert _affected_source(xml, old, same) == []
    old.close()
    new.close()
    same.close()


def test_affected_kind_change_is_changed(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Сумма", "", "Число", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Валюты", (("Свойство", "Сумма", "", "Число", ()),))
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Сумма", "Сумма")))
    rows = _affected_source(xml, old, new)
    assert rows[0]["removed"] == []
    changed = rows[0]["changed"][0]
    assert changed["path"] == "Сумма"
    assert changed["old_kind"] == "Реквизит"
    assert changed["new_kind"] == "Свойство"
    same_b = StructureBuilder(tmp_path / "same.sqlite")
    same_b.add("Справочник", "Валюты", (("Реквизит", "Сумма", "", "Число", ()),))
    same_b.conn.commit()
    same = _open_built(tmp_path / "same.sqlite")
    assert _affected_source(xml, old, same) == []
    old.close()
    new.close()
    same.close()


def test_affected_tabular_vs_register_both_sides(tmp_path: Path) -> None:
    header = ("Реквизит", "Номер", "", "Строка", ())
    tabular = (
        "ТабличнаяЧасть",
        "Товары",
        "",
        "",
        (("Реквизит", "К", "", "Строка", ()),),
    )
    movement = (
        "НаборДвижений",
        "Товары",
        "",
        "",
        (("Измерение", "К", "", "Строка", ()),),
    )
    xml_tc = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            '<Группа><Источник Имя="Товары" Вид="ТабличнаяЧасть"/>'
            '<Приемник Имя="Товары" Вид="ТабличнаяЧасть"/>' + _pks("К", "К") + "</Группа>",
        )
    )
    xml_mv = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            '<Группа><Источник Имя="Товары" Вид="НаборДвижений"/>'
            '<Приемник Имя="Товары" Вид="НаборДвижений"/>'
            + (
                '<Свойство><Источник Имя="К" Вид="Измерение"/>'
                '<Приемник Имя="К" Вид="Измерение"/></Свойство>'
            )
            + "</Группа>",
        )
    )
    old, gone_mv = _doc_pair(tmp_path, (header, tabular, movement), (header, tabular), "mv")
    rows = _affected_source(xml_tc, old, gone_mv)
    removed = {
        (item["path"], item["kind"], item["parent_kind"]): item for item in rows[0]["removed"]
    }
    assert removed[("Товары", "НаборДвижений", "")]["used_by"] == []
    assert ("Товары", "ТабличнаяЧасть", "") not in removed
    old.close()
    gone_mv.close()
    old, gone_tc = _doc_pair(tmp_path, (header, tabular, movement), (header, movement), "tc")
    rows = _affected_source(xml_mv, old, gone_tc)
    removed = {
        (item["path"], item["kind"], item["parent_kind"]): item for item in rows[0]["removed"]
    }
    assert removed[("Товары", "ТабличнаяЧасть", "")]["used_by"] == []
    assert ("Товары", "НаборДвижений", "") not in removed
    old.close()
    gone_tc.close()


def test_affected_tabular_attr_removed_register_homonym_kept(tmp_path: Path) -> None:
    header = ("Реквизит", "Номер", "", "Строка", ())
    old_props = (
        header,
        (
            "ТабличнаяЧасть",
            "Товары",
            "",
            "",
            (("Реквизит", "К", "", "Строка", ()), ("Реквизит", "Дата", "", "Дата", ())),
        ),
        (
            "НаборДвижений",
            "Товары",
            "",
            "",
            (("Измерение", "К", "", "Строка", ()), ("Реквизит", "Дата", "", "Дата", ())),
        ),
    )
    new_props = (
        header,
        ("ТабличнаяЧасть", "Товары", "", "", (("Реквизит", "К", "", "Строка", ()),)),
        (
            "НаборДвижений",
            "Товары",
            "",
            "",
            (("Измерение", "К", "", "Строка", ()), ("Реквизит", "Дата", "", "Дата", ())),
        ),
    )
    old, new = _doc_pair(tmp_path, old_props, new_props, "hom")
    xml = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            '<Группа><Источник Имя="Товары" Вид="ТабличнаяЧасть"/>'
            '<Приемник Имя="Товары" Вид="ТабличнаяЧасть"/>' + _pks("Дата", "Дата") + "</Группа>",
        )
    )
    rows = _affected_source(xml, old, new)
    removed = {(item["path"], item["parent_kind"]): item for item in rows[0]["removed"]}
    assert removed[("Товары.Дата", "ТабличнаяЧасть")]["used_by"] == ["ПКО «Д» / ПКС Товары/Дата"]
    assert ("Товары.Дата", "НаборДвижений") not in removed
    kept_xml = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            '<Группа><Источник Имя="Товары" Вид="НаборДвижений"/>'
            '<Приемник Имя="Товары" Вид="НаборДвижений"/>' + _pks("Дата", "Дата") + "</Группа>",
        )
    )
    kept = _affected_source(kept_xml, old, new)
    assert all(item["path"] != "Товары.Дата" or not item["used_by"] for item in kept[0]["removed"])
    old.close()
    new.close()


def test_affected_empty_group_and_one_sided_group(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add(
        "Справочник",
        "А",
        (("Реквизит", "ИНН", "", "Строка", ()), ("Реквизит", "Х", "", "Строка", ())),
    )
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "А", (("Реквизит", "Х", "", "Строка", ()),))
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    empty = _rules_xml(
        _pko(
            "А",
            "СправочникСсылка.А",
            "СправочникСсылка.А",
            '<Группа><Источник Имя="" Вид=""/><Приемник Имя="" Вид=""/>'
            + _pks("ИНН", "ИНН")
            + "</Группа>",
        )
    )
    rows = _affected_source(empty, old, new)
    inn = next(item for item in rows[0]["removed"] if item["path"] == "ИНН")
    assert inn["used_by"] == ["ПКО «А» / ПКС #1/ИНН"]
    one_sided = _rules_xml(
        _pko(
            "А",
            "СправочникСсылка.А",
            "СправочникСсылка.А",
            '<Группа><Источник Имя="" Вид="ТабличнаяЧасть"/>'
            '<Приемник Имя="Товары" Вид="ТабличнаяЧасть"/>' + _pks("ИНН", "ИНН") + "</Группа>",
        )
    )
    rows = _affected_source(one_sided, old, new)
    inn = next(item for item in rows[0]["removed"] if item["path"] == "ИНН")
    assert inn["used_by"] == []
    old.close()
    new.close()


def _group(source: str, target: str, body: str, extra: str = "") -> str:
    """Группа ПКС; пустое имя стороны — и пустой вид, как пишет КД."""
    source_kind = "ТабличнаяЧасть" if source else ""
    target_kind = "ТабличнаяЧасть" if target else ""
    return (
        f'<Группа>{extra}<Источник Имя="{source}" Вид="{source_kind}"/>'
        f'<Приемник Имя="{target}" Вид="{target_kind}"/>{body}</Группа>'
    )


def test_affected_groups_agree_with_validate(tmp_path: Path) -> None:
    """Какие реквизиты читает группа, `affected` и `rules_validate` решают одинаково.

    Удалены реквизит шапки и одноимённая колонка ТЧ: задетым должен быть ровно тот, на который
    `rules_validate` ругается по новой структуре.
    """
    kept = ("Реквизит", "Х", "", "Строка", ())
    gone = ("Реквизит", "ИНН", "", "Строка", ())
    old, new = _doc_pair(
        tmp_path,
        (kept, gone, ("ТабличнаяЧасть", "Товары", "", "", (kept, gone))),
        (kept, ("ТабличнаяЧасть", "Товары", "", "", (kept,))),
    )
    handler = "<ПередОбработкойВыгрузки>КоллекцияОбъектов = Т;</ПередОбработкойВыгрузки>"
    body = _pks("ИНН", "ИНН")
    cases = {
        _group("", "", body): "ИНН",
        # Вид приёмника пуст — простая группировка, хотя в источнике названа ТЧ (БСП:11656).
        _group("Товары", "", body): "ИНН",
        # Источник пуст — берётся `Источник[ПКГС.Приемник]` (БСП:11768-11770).
        _group("", "Товары", body): "Товары.ИНН",
        _group("Товары", "Товары", body): "Товары.ИНН",
        # Коллекция из обработчика: по структуре её не узнать.
        _group("", "Товары", body, handler): None,
    }
    for group, expected in cases.items():
        xml = _rules_xml(_pko("Д", "ДокументСсылка.Д", "ДокументСсылка.Д", group))
        rows = _affected_source(xml, old, new)
        used = [item["path"] for item in rows[0]["removed"] if item["used_by"]]
        assert used == ([expected] if expected else []), group
        issues = check_structures(load_exchange_rules(xml), new, None).issues
        broken = [i.address for i in issues if i.check == "structure.pks_source"]
        by_affected = [a for item in rows[0]["removed"] for a in item["used_by"]]
        assert by_affected == broken, group
    old.close()
    new.close()


def test_affected_group_source_taken_by_target_name(tmp_path: Path) -> None:
    """Источник группы пуст, а ТЧ с именем приёмника удалена: группа названа в `used_by`."""
    kept = ("Реквизит", "Х", "", "Строка", ())
    old, new = _doc_pair(tmp_path, (kept, ("ТабличнаяЧасть", "Товары", "", "", (kept,))), (kept,))
    xml = _rules_xml(
        _pko("Д", "ДокументСсылка.Д", "ДокументСсылка.Д", _group("", "Товары", _pks("Х", "Х")))
    )
    used = {item["path"]: item["used_by"] for item in _affected_source(xml, old, new)[0]["removed"]}
    assert used == {
        "Товары": ["ПКО «Д» / ПКС Товары"],
        "Товары.Х": ["ПКО «Д» / ПКС Товары/Х"],
    }
    old.close()
    new.close()


def test_affected_disabled_pks(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Валюты", ())
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    disabled = _rules_xml(
        _pko(
            "Валюты",
            PKO_CATALOG,
            PKO_CATALOG,
            '<Свойство Отключить="true"><Источник Имя="Код" Вид="Реквизит"/>'
            '<Приемник Имя="Код" Вид="Реквизит"/></Свойство>',
        )
    )
    rows = _affected_source(disabled, old, new)
    item = next(row for row in rows[0]["removed"] if row["path"] == "Код")
    assert item["used_by"] == []
    assert item["used_by_disabled"] == ["ПКО «Валюты» / ПКС Код"]
    enabled = _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG, _pks("Код", "Код")))
    item = next(
        row for row in _affected_source(enabled, old, new)[0]["removed"] if row["path"] == "Код"
    )
    assert item["used_by"] == ["ПКО «Валюты» / ПКС Код"]
    assert "used_by_disabled" not in item
    old.close()
    new.close()


def test_affected_pvd_disabled_group(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Валюты", (("Реквизит", "Код", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Валюты", ())
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        "",
        extra=(
            '<ПравилаВыгрузкиДанных><Группа Отключить="true"><Код>Г</Код>'
            "<Правило><Код>В</Код><ОбъектВыборки>СправочникСсылка.Валюты</ОбъектВыборки>"
            "</Правило></Группа></ПравилаВыгрузкиДанных>"
        ),
    )
    rows = _affected_source(xml, old, new)
    assert rows[0]["address"] == "ПВД «В»"
    assert rows[0]["disabled"] is True
    enabled = _rules_xml(
        "",
        extra=(
            "<ПравилаВыгрузкиДанных><Правило><Код>В</Код>"
            "<ОбъектВыборки>СправочникСсылка.Валюты</ОбъектВыборки>"
            "</Правило></ПравилаВыгрузкиДанных>"
        ),
    )
    assert "disabled" not in _affected_source(enabled, old, new)[0]
    old.close()
    new.close()


def test_affected_registration_filters_and_plan(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "А", (("Реквизит", "ИНН", "", "Строка", ()),))
    old_b.add(
        "ПланОбмена",
        "ПО",
        (("Реквизит", "Режим", "", "Строка", ()), ("Реквизит", "Орг", "", "Строка", ())),
    )
    old_b.add("НаборКонстант", "КонстантыНабор", (("Реквизит", "К1", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "А", (("Реквизит", "ИНН", "", "Число", ()),))
    new_b.add(
        "ПланОбмена",
        "ПО",
        (("Реквизит", "Режим", "", "Число", ()), ("Реквизит", "Орг", "", "Строка", ())),
    )
    new_b.add("НаборКонстант", "КонстантыНабор", (("Реквизит", "К1", "", "Строка", ()),))
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = """<ПравилаРегистрации>
<ВерсияФормата>2.01</ВерсияФормата>
<ПланОбмена Имя="ПО">ПО</ПланОбмена>
<ПравилаРегистрацииОбъектов>
<Правило Валидное="true"><Код>1</Код>
<ОбъектМетаданныхИмя>Справочник.А</ОбъектМетаданныхИмя>
<РеквизитРежимаВыгрузки>Режим</РеквизитРежимаВыгрузки>
<ОтборПоСвойствамОбъекта>
<ЭлементОтбора><СвойствоОбъекта>ИНН</СвойствоОбъекта></ЭлементОтбора>
</ОтборПоСвойствамОбъекта>
</Правило>
<Правило Валидное="true"><Код>2</Код>
<ОбъектМетаданныхИмя>Константа.К1</ОбъектМетаданныхИмя>
</Правило>
</ПравилаРегистрацииОбъектов>
</ПравилаРегистрации>""".encode()
    path = tmp_path / "reg.xml"
    path.write_bytes(xml)
    warnings: list[str] = []
    rows = affected_rules(
        load_registration_rules(path),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        warnings,
    )
    catalog = next(row for row in rows if row["object"] == "Справочник.А")
    inn = next(item for item in catalog["changed"] if item["path"] == "ИНН")
    assert inn["used_by"] == ["ПРО «Справочник.А»"]
    plan = next(row for row in rows if row["object"] == "ПланОбмена.ПО")
    mode = next(item for item in plan["changed"] if item["path"] == "Режим")
    assert mode["used_by"] == ["ПРО «Справочник.А»"]
    assert all("Константа.К1" not in item for item in warnings)
    unused_xml = xml.replace(
        "<СвойствоОбъекта>ИНН</СвойствоОбъекта>".encode(),
        "<СвойствоОбъекта>Код</СвойствоОбъекта>".encode(),
    )
    path.write_bytes(unused_xml)
    rows = affected_rules(
        load_registration_rules(path),
        {"source": compare_structures(old, new), "target": None},
        {"source": old, "target": None},
        {"source": new, "target": None},
        [],
    )
    catalog = next(row for row in rows if row["object"] == "Справочник.А")
    inn = next(item for item in catalog["changed"] if item["path"] == "ИНН")
    assert inn["used_by"] == []
    old.close()
    new.close()


def test_mentions_full_value_and_constant(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "А", (("Реквизит", "Х", "", "Строка", ()),))
    old_b.add("Перечисление", "Э", values=(("Да", ""), ("Нет", "")))
    old_b.add("ПланСчетов", "Хоз", values=(("Касса", ""),))
    old_b.add("НаборКонстант", "КонстантыНабор", (("Реквизит", "Конст1", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "А", (("Реквизит", "Х", "", "Строка", ()),))
    new_b.add("Перечисление", "Э", values=(("Да", ""),))
    new_b.add("ПланСчетов", "Хоз")
    new_b.add("НаборКонстант", "КонстантыНабор")
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko(
            "Чужое",
            "СправочникСсылка.А",
            "СправочникСсылка.А",
            handlers=(
                "<ПередВыгрузкой>Х = Перечисления.Э.Нет; К = Константы.Конст1;</ПередВыгрузкой>"
            ),
        ),
        extra=(
            '<Алгоритмы><Алгоритм Имя="Ал"><Текст>'
            "Х = Перечисления.Э.Нет;\n"
            "С = ПланыСчетов.Хоз.Касса;\n"
            "К = Константы.Конст1.Получить();"
            "</Текст></Алгоритм></Алгоритмы>"
        ),
        head="<ПередВыгрузкойДанных>Х = Перечисления.Э.Нет;</ПередВыгрузкойДанных>",
    )
    rows = _mentions_source(xml, old, new)
    names = {(row["address"], row["name"], row["by"]) for row in rows}
    assert ("алгоритм «Ал»", "Перечисление.Э.Нет", "full_name") in names
    assert ("алгоритм «Ал»", "ПланСчетов.Хоз.Касса", "full_name") in names
    assert ("алгоритм «Ал»", "Константа.Конст1", "full_name") in names
    assert ("ПКО «Чужое»", "Перечисление.Э.Нет", "full_name") in names
    assert ("Конвертация", "Перечисление.Э.Нет", "full_name") in names
    clean = _rules_xml(
        _pko("Чужое", "СправочникСсылка.А", "СправочникСсылка.А"),
        extra=(
            '<Алгоритмы><Алгоритм Имя="Ал"><Текст>'
            "Х = Перечисления.Э.Да;"
            "</Текст></Алгоритм></Алгоритмы>"
        ),
    )
    assert _mentions_source(clean, old, new) == []
    old.close()
    new.close()


def test_mentions_forms_spaces_and_search_fields(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Удал")
    old_b.add("Документ", "Д")
    old_b.add("РегистрСведений", "Р")
    old_b.add("Справочник", "А", (("Реквизит", "ИНН", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "А", ())
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko(
            "А",
            "СправочникСсылка.А",
            "СправочникСсылка.А",
            handlers=(
                '<ПоследовательностьПолейПоиска>СтрокаИменСвойствПоиска = "Наименование,ИНН";'
                "</ПоследовательностьПолейПоиска>"
                '<ПередЗагрузкой>Х = Объект["ИНН"];</ПередЗагрузкой>'
            ),
        ),
        extra=(
            '<Алгоритмы><Алгоритм Имя="Ал"><Текст>'
            'Т = Тип("СправочникВыборка.Удал");\n'
            'Т = Тип("СправочникМенеджер.Удал");\n'
            'Т = Тип("РегистрСведенийНаборЗаписей.Р");\n'
            "Х = Документы . Д . СоздатьДокумент();\n"
            'Х = "ВЫБРАТЬ * ИЗ Справочник.\n|Удал"'
            "</Текст></Алгоритм></Алгоритмы>"
        ),
    )
    rows = find_mentions(
        load_exchange_rules(xml),
        {"source": compare_structures(old, new), "target": compare_structures(old, new)},
        {"source": old, "target": old},
        {"source": new, "target": new},
        [],
    )
    names = {row["name"] for row in rows}
    assert "Справочник.Удал" in names
    assert "Документ.Д" in names
    assert "РегистрСведений.Р" in names
    assert any(
        row["event"] == "ПоследовательностьПолейПоиска" and row["name"].endswith(".ИНН")
        for row in rows
    )
    assert any(row["event"] == "ПередЗагрузкой" and row["name"].endswith(".ИНН") for row in rows)
    clean = _rules_xml(
        _pko(
            "А",
            "СправочникСсылка.А",
            "СправочникСсылка.А",
            handlers=(
                "<ПоследовательностьПолейПоиска>"
                'СтрокаИменСвойствПоиска = "Наименование";'
                "</ПоследовательностьПолейПоиска>"
            ),
        ),
        extra=(
            '<Алгоритмы><Алгоритм Имя="Ал"><Текст>'
            'Т = Тип("СправочникВыборка.А");'
            "</Текст></Алгоритм></Алгоритмы>"
        ),
    )
    clean_names = {row["name"] for row in _mentions_source(clean, old, new)}
    assert "Справочник.Удал" not in clean_names
    old.close()
    new.close()


def test_mentions_pko_code_separator_and_pvd_objects(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "А", (("Реквизит", "ИНН", "", "Строка", ()),))
    old_b.add("Справочник", "Б", (("Реквизит", "ИНН", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "А", ())
    new_b.add("Справочник", "Б", (("Реквизит", "ИНН", "", "Строка", ()),))
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko(
            "Спр / А",
            "СправочникСсылка.А",
            "СправочникСсылка.А",
            _pks("ИНН", "ИНН", "<ПередВыгрузкой>Х = Источник.ИНН;</ПередВыгрузкой>"),
        )
        + _pko("П", "СправочникСсылка.Б", "СправочникСсылка.Б"),
        extra=(
            "<ПравилаВыгрузкиДанных><Правило><Код>В</Код>"
            "<КодПравилаКонвертации>П</КодПравилаКонвертации>"
            "<ОбъектВыборки>СправочникСсылка.А</ОбъектВыборки>"
            "<ПередВыгрузкойОбъекта>Х = Объект.ИНН;</ПередВыгрузкойОбъекта>"
            "</Правило></ПравилаВыгрузкиДанных>"
        ),
    )
    rows = _mentions_source(xml, old, new)
    addresses = {row["address"] for row in rows if row["name"].endswith(".ИНН")}
    assert "ПКО «Спр / А» / ПКС ИНН" in addresses
    assert "ПВД «В»" in addresses
    clean = _rules_xml(
        _pko("П", "СправочникСсылка.Б", "СправочникСсылка.Б")
        + _pko(
            "СпрА",
            "СправочникСсылка.Б",
            "СправочникСсылка.Б",
            handlers="<ПередВыгрузкой>Х = Источник.ИНН;</ПередВыгрузкой>",
        )
    )
    assert all(not row["name"].endswith(".ИНН") for row in _mentions_source(clean, old, new))
    old.close()
    new.close()


def test_mentions_parameter_type_and_fragment(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "Удал")
    old_b.add("Справочник", "А")
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "А")
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko("П", "СправочникСсылка.А", "СправочникСсылка.А"),
        head='<Параметры><Параметр Имя="П1" ТипЗначения="СправочникСсылка.Удал"/></Параметры>',
    )
    rows = _mentions_source(xml, old, new)
    row = next(item for item in rows if item["event"] == "ТипЗначения")
    assert row["name"] == "Справочник.Удал"
    assert row["by"] == "full_name"
    assert row["fragment"] == "СправочникСсылка.Удал"
    assert row["match"] == "text"
    clean = _rules_xml(
        _pko("П", "СправочникСсылка.А", "СправочникСсылка.А"),
        head='<Параметры><Параметр Имя="П1" ТипЗначения="СправочникСсылка.А"/></Параметры>',
    )
    assert _mentions_source(clean, old, new) == []
    old.close()
    new.close()


def test_mentions_compile_and_reads_do_not_grow(tmp_path: Path) -> None:
    def build(removed: int, rules: int) -> tuple[sqlite3.Connection, sqlite3.Connection, bytes]:
        old_b = StructureBuilder(tmp_path / f"old_{removed}_{rules}.sqlite")
        old_b.add("Справочник", "Живой", (("Реквизит", "Код", "", "Строка", ()),))
        for index in range(removed):
            old_b.add("Справочник", f"У{index}")
        old_b.conn.commit()
        new_b = StructureBuilder(tmp_path / f"new_{removed}_{rules}.sqlite")
        new_b.add("Справочник", "Живой", (("Реквизит", "Код", "", "Строка", ()),))
        new_b.conn.commit()
        body = "".join(
            _pko(
                f"П{index}",
                "СправочникСсылка.Живой",
                "СправочникСсылка.Живой",
                handlers="<ПередВыгрузкой>Х = Источник.Код;</ПередВыгрузкой>",
            )
            for index in range(rules)
        )
        return (
            _open_built(tmp_path / f"old_{removed}_{rules}.sqlite"),
            _open_built(tmp_path / f"new_{removed}_{rules}.sqlite"),
            _rules_xml(body),
        )

    def measure(removed: int, rules: int) -> tuple[int, int]:
        old, new, xml = build(removed, rules)
        calls = {"n": 0}
        original = re.compile

        def wrapped(pattern: str, flags: int = 0) -> re.Pattern[str]:
            calls["n"] += 1
            return original(pattern, flags)

        old_reader, new_reader = SideReader(old), SideReader(new)
        re.compile = wrapped  # type: ignore[method-assign]
        try:
            upgrade_mod.find_mentions(
                load_exchange_rules(xml),
                {"source": compare_structures(old, new), "target": None},
                {"source": old_reader, "target": None},
                {"source": new_reader, "target": None},
                [],
            )
            reads = old_reader.property_reads + new_reader.property_reads
        finally:
            re.compile = original  # type: ignore[method-assign]
        old.close()
        new.close()
        return calls["n"], reads

    first = measure(1, 1)
    second = measure(8, 1)
    third = measure(1, 6)
    assert first[0] == second[0] == third[0]
    assert first[1] == second[1] == third[1]


def _leaf_pair(tmp_path: Path) -> tuple[sqlite3.Connection, sqlite3.Connection]:
    inn = ("Реквизит", "ИНН", "", "Строка", ())
    code = ("Реквизит", "Код", "", "Строка", ())
    return _doc_pair(
        tmp_path,
        (code, inn, ("ТабличнаяЧасть", "Строки", "", "", (code, inn))),
        (code, ("ТабличнаяЧасть", "Строки", "", "", (code,))),
        "leaf",
    )


def test_mentions_leaf_after_call_and_index(tmp_path: Path) -> None:
    """Перед точкой бывает не имя, а скобка: вызов или индекс коллекции."""
    old, new = _leaf_pair(tmp_path)
    code = "А = Источник.ПолучитьОбъект().ИНН;\nБ = Источник.Строки[0].ИНН;\nВ = Источник.Код;"
    xml = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            handlers=f"<ПередВыгрузкой>{code}</ПередВыгрузкой>",
        )
    )
    rows = _mentions_source(xml, old, new)
    assert [(row["line"], row["by"]) for row in rows] == [(1, "name"), (2, "name")]
    # Реквизит удалён и в шапке, и в табличной части: имя не выбирается молча.
    assert {row["name"] for row in rows} == {"Документ.Д.ИНН или Документ.Д.Строки.ИНН"}
    old.close()
    new.close()


def test_reader_finds_objects_like_find_object(tmp_path: Path) -> None:
    """Быстрый поиск объекта обязан отвечать так же, как `find_object` проверок."""
    builder = StructureBuilder(tmp_path / "s.sqlite")
    builder.add("Справочник", "Валюты")
    builder.add("Справочник", "Склады")
    builder.add("Документ", "Склады")
    builder.conn.commit()
    conn = _open_built(tmp_path / "s.sqlite")
    reader = SideReader(conn)
    names = (
        "Справочник.Валюты",
        "СправочникСсылка.Валюты",
        "Валюты",
        "Склады",
        "Документ.Склады",
        "Справочник.валюты",
        "Справочник.Нет",
        "Нет",
        "",
    )
    for name in names:
        expected = find_object(conn, name)
        found = reader.find(name)
        if isinstance(expected, NotFound):
            assert found is None, name
        else:
            assert found is not None, name
            assert found["id"] == expected["id"], name
    conn.close()


def test_affected_removed_object_caps_used_by(tmp_path: Path) -> None:
    props = tuple(("Реквизит", f"Р{index:02}", "", "Строка", ()) for index in range(25))
    old, new = _doc_pair(tmp_path, props, props, "cap")
    new.execute("DELETE FROM properties")
    new.execute("DELETE FROM objects")
    body = "".join(_pks(f"Р{index:02}", f"Р{index:02}") for index in range(25))
    rows = _affected_source(
        _rules_xml(_pko("Д", "ДокументСсылка.Д", "ДокументСсылка.Д", body)), old, new
    )
    assert rows[0]["object_removed"] is True
    assert (len(rows[0]["used_by"]), rows[0]["used_by_total"]) == (20, 25)
    old.close()
    new.close()


def test_mentions_root_attribute_is_not_the_nested_one(tmp_path: Path) -> None:
    """Удалён реквизит табличной части, одноимённый реквизит шапки остался."""
    inn = ("Реквизит", "ИНН", "", "Строка", ())
    count = ("Реквизит", "Количество", "", "Число", ())
    old, new = _doc_pair(
        tmp_path,
        (inn, ("ТабличнаяЧасть", "Строки", "", "", (inn, count))),
        (inn, ("ТабличнаяЧасть", "Строки", "", "", ())),
        "root",
    )
    lines = (
        "А = Источник.ИНН;",
        "Б = СтрокаТЧ.ИНН;",
        "В = Источник.Строки.Количество();",
        "Г = СтрокаТЧ.Количество;",
        "Д = Источник.Количество;",
        "Е = Ссылка.Источник.ИНН;",
    )
    code = "\n".join(lines)
    xml = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            handlers=f"<ПередВыгрузкой>{code}</ПередВыгрузкой>",
        )
    )
    rows = _mentions_source(xml, old, new)
    # Строка 5: в шапке такого реквизита нет, поэтому обращение показывается.
    assert [(row["line"], row["name"]) for row in rows] == [
        (2, "Документ.Д.Строки.ИНН"),
        (4, "Документ.Д.Строки.Количество"),
        (5, "Документ.Д.Строки.Количество"),
        (6, "Документ.Д.Строки.ИНН"),
    ]
    old.close()
    new.close()


def test_mentions_root_attribute_removed_in_header(tmp_path: Path) -> None:
    old, new = _leaf_pair(tmp_path)
    xml = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            handlers="<ПередВыгрузкой>А = Источник.ИНН;</ПередВыгрузкой>",
        )
    )
    assert [row["name"] for row in _mentions_source(xml, old, new)] == ["Документ.Д.ИНН"]
    old.close()
    new.close()


def test_mentions_search_field_line(tmp_path: Path) -> None:
    """Строка — где стоит литерал, а не где имя впервые встретилось частью другого слова."""
    old, new = _leaf_pair(tmp_path)
    code = "\n".join(
        (
            'ДанныеИНН = 1; // "ИНН"',
            'СтрокаИменСвойствПоиска = "Код";',
            'СтрокаИменСвойствПоиска = "Код,ИНН";',
        )
    )
    xml = _rules_xml(
        _pko(
            "Д",
            "ДокументСсылка.Д",
            "ДокументСсылка.Д",
            handlers=f"<ПоследовательностьПолейПоиска>{code}</ПоследовательностьПолейПоиска>",
        )
    )
    rows = find_mentions(
        load_exchange_rules(xml),
        {"source": None, "target": compare_structures(old, new)},
        {"source": None, "target": old},
        {"source": None, "target": new},
        [],
    )
    assert [(row["line"], row["fragment"]) for row in rows] == [
        (3, 'СтрокаИменСвойствПоиска = "Код,ИНН";')
    ]
    old.close()
    new.close()


def test_diff_skipped_pairs_and_substring() -> None:
    old = ValidationReport()
    new = ValidationReport()
    old.skip("X.c", "ПКО «А»: непрозрачно")
    new.skip("X.c", "ПКО «А»: непрозрачно")
    new.skip("X.c", "ПКО «Б»: непрозрачно")
    result = diff_reports(old, new)
    assert result.skipped == [
        {"check": "X.c", "reason": "ПКО «А»: непрозрачно", "run": "both"},
        {"check": "X.c", "reason": "ПКО «Б»: непрозрачно", "run": "new"},
    ]
    text = _summary(
        {
            "new": 0,
            "changed": 0,
            "gone": 1,
            "same": 0,
            "affected": 0,
            "affected_used": 0,
            "mentions": 0,
        },
        result.skipped,
    )
    assert "не выполнялись на новой структуре: X.c" in text
    old = ValidationReport()
    new = ValidationReport()
    new.skip("X.c", "ПКО «АБ»: x; ПКО «А»: y1")
    new.skip("X.c", "ПКО «А»: y")
    result = diff_reports(old, new)
    reasons = {item["reason"] for item in result.skipped}
    assert reasons == {"ПКО «АБ»: x; ПКО «А»: y1", "ПКО «А»: y"}
    both = ValidationReport()
    both.skip("X.c", "ПКО «А»: непрозрачно")
    same = diff_reports(both, both)
    assert same.skipped == [{"check": "X.c", "reason": "ПКО «А»: непрозрачно", "run": "both"}]
    same_text = _summary(
        {
            "new": 0,
            "changed": 0,
            "gone": 0,
            "same": 0,
            "affected": 0,
            "affected_used": 0,
            "mentions": 0,
        },
        same.skipped,
    )
    assert "не выполнялись на новой структуре" not in same_text
    assert "Не выполнены в обоих прогонах: X.c" in same_text


def test_gone_object_removed_summary(tmp_path: Path) -> None:
    old_b = StructureBuilder(tmp_path / "old.sqlite")
    old_b.add("Справочник", "А", (("Реквизит", "Х", "", "Строка", ()),))
    old_b.conn.commit()
    new_b = StructureBuilder(tmp_path / "new.sqlite")
    new_b.add("Справочник", "Б", (("Реквизит", "Х", "", "Строка", ()),))
    new_b.conn.commit()
    old = _open_built(tmp_path / "old.sqlite")
    new = _open_built(tmp_path / "new.sqlite")
    xml = _rules_xml(
        _pko(
            "А",
            "",
            "СправочникСсылка.А",
            _pks("", "Нет1") + _pks("", "Нет2") + _pks("", "Х"),
        )
    )
    rules = load_exchange_rules(xml)
    gone = diff_reports(
        check_structures(rules, None, old),
        check_structures(rules, None, new),
    ).gone
    affected = affected_rules(
        rules,
        {"source": None, "target": compare_structures(old, new)},
        {"source": None, "target": old},
        {"source": None, "target": new},
        [],
    )
    count = annotate_gone(gone, affected)
    assert count >= 1
    assert any(row.get("object_removed") is True for row in gone)
    assert all(
        row.get("object_removed") is True
        for row in gone
        if str(row["address"]).startswith("ПКО «А»")
    )
    text = _summary(
        {
            "new": 0,
            "changed": 0,
            "gone": len(gone),
            "same": 0,
            "affected": 1,
            "affected_used": 1,
            "mentions": 0,
        },
        [],
        count,
    )
    assert "не доказывает исправления" in text
    kept = StructureBuilder(tmp_path / "kept.sqlite")
    kept.add("Справочник", "А", (("Реквизит", "Х", "", "Строка", ()),))
    kept.conn.commit()
    same = _open_built(tmp_path / "kept.sqlite")
    gone_same = diff_reports(
        check_structures(rules, None, old),
        check_structures(rules, None, same),
    ).gone
    affected_same = affected_rules(
        rules,
        {"source": None, "target": compare_structures(old, same)},
        {"source": None, "target": old},
        {"source": None, "target": same},
        [],
    )
    assert annotate_gone(gone_same, affected_same) == 0
    old.close()
    new.close()
    same.close()


def test_service_warnings_missing_side_and_objects(tmp_path: Path) -> None:
    service = _service(tmp_path)
    _load_md83(service, "src-old")
    cloned = _clone_structure(service, "src-old", "src-new")
    _bump_version(cloned)
    body = "".join(
        _pko(f"П{index}", "СправочникСсылка.Валюты", "СправочникСсылка.Валюты")
        for index in range(300)
    )
    project = service.rules_open(str(_write_rules(tmp_path / "many.xml", _rules_xml(body))))[
        "project_id"
    ]
    service.rules_validate(project, "src-old", None, None, None, 0, 20)
    result = service.rules_upgrade_check(
        project, new_source_structure="src-new", source_structure="src-old"
    )
    side_warnings = [item for item in result["warnings"] if "Нет структуры" in item]
    assert len(side_warnings) == 1
    missing_body = "".join(
        _pko(f"П{index}", f"СправочникСсылка.Нет{index}", PKO_CATALOG) for index in range(12)
    )
    project = service.rules_open(
        str(_write_rules(tmp_path / "miss.xml", _rules_xml(missing_body)))
    )["project_id"]
    _load_md83(service, "tgt-old")
    service.rules_validate(project, "src-old", "tgt-old", None, None, 0, 20)
    result = service.rules_upgrade_check(
        project,
        new_source_structure="src-new",
        source_structure="src-old",
        target_structure="tgt-old",
    )
    object_warnings = [
        item for item in result["warnings"] if "не найдены в прежней структуре" in item
    ]
    assert len(object_warnings) == 1
    assert "12" in object_warnings[0]
    clean = service.rules_open(
        str(_write_rules(tmp_path / "ok.xml", _rules_xml(_pko("Валюты", PKO_CATALOG, PKO_CATALOG))))
    )["project_id"]
    service.rules_validate(clean, "src-old", "tgt-old", None, None, 0, 20)
    cloned_t = _clone_structure(service, "tgt-old", "tgt-new")
    _bump_version(cloned_t)
    result = service.rules_upgrade_check(clean, new_target_structure="tgt-new")
    assert all("не найдены в прежней структуре" not in item for item in result["warnings"])


def test_service_duplicate_pko_code_warning(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    xml = _rules_xml(
        _pko("П", PKO_CATALOG, PKO_CATALOG) + _pko("П", "СправочникСсылка.Банки", PKO_CATALOG)
    )
    project = service.rules_open(str(_write_rules(tmp_path / "dup.xml", xml)))["project_id"]
    service.rules_validate(project, "src-old", "tgt-old", None, None, 0, 20)
    cloned = _clone_structure(service, "tgt-old", "tgt-new")
    _bump_version(cloned)
    result = service.rules_upgrade_check(project, new_target_structure="tgt-new")
    assert any("Повтор кода ПКО" in item and "П" in item for item in result["warnings"])
    clean_project = service.rules_open(
        str(_write_rules(tmp_path / "one.xml", _rules_xml(_pko("П", PKO_CATALOG, PKO_CATALOG))))
    )["project_id"]
    service.rules_validate(clean_project, "src-old", "tgt-old", None, None, 0, 20)
    clean = service.rules_upgrade_check(clean_project, new_target_structure="tgt-new")
    assert all("Повтор кода ПКО" not in item for item in clean["warnings"])


def test_service_affected_used_in_counts(tmp_path: Path) -> None:
    service, project = _prepared_exchange(tmp_path)
    cloned = _clone_structure(service, "tgt-old", "tgt-new")
    _exec(
        cloned,
        "DELETE FROM properties WHERE path='Код' AND object_id=("
        "SELECT id FROM objects WHERE kind='Справочник' AND name='Валюты')",
    )
    _bump_version(cloned)
    result = service.rules_upgrade_check(
        project, new_target_structure="tgt-new", section="affected"
    )
    assert result["counts"]["affected_used"] >= 1
    assert "из них с удалением или используемым изменением" in result["summary"]
    unused_clone = _clone_structure(service, "tgt-old", "tgt-same")
    _bump_version(unused_clone)
    same = service.rules_upgrade_check(project, new_target_structure="tgt-same")
    assert same["counts"]["affected_used"] == 0
