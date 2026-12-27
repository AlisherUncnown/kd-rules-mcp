"""Сверка выборок: код чтения, разбор ответа, сравнение значений и запросы по ПКО."""

import re
from pathlib import Path

import pytest

from kd_rules_mcp.errors import LiveParseError, LiveStageError
from kd_rules_mcp.kd2.model import ExchangeRules
from kd_rules_mcp.kd2.rules_io import load_rules
from kd_rules_mcp.live.codegen.compare import rows_code
from kd_rules_mcp.live.compare import compare_sides, parse_side
from kd_rules_mcp.live.compare_rules import enum_map, pko_queries

A, B, C = (f"{digit * 8}-0000-0000-0000-000000000000" for digit in "abc")
ZERO = "00000000-0000-0000-0000-000000000000"
TYPES = ["Справочник.Контрагенты", "Перечисление.Виды"]


def side(columns, *rows, refs=None, count=None, max_rows=100, types=None):
    """Выборка, как её отдаёт код базы; `refs` — существующие объекты с представлением."""
    return parse_side(
        {
            "columns": list(columns),
            "count": len(rows) if count is None else count,
            "rows": [list(row) for row in rows],
            "types": types or TYPES,
            "refs": {"0": {A: "Альфа", B: "Бета"} if refs is None else refs},
            "read_at": "2026-12-22T10:00:00",
        },
        max_rows,
    )


def one(left, right, **kwargs):
    """Единственное поле единственной общей строки."""
    refs = kwargs.pop("target_refs", None)
    result = compare_sides(
        side("КП", ["s1", left]), side("КП", ["s1", right], refs=refs), ["К"], **kwargs
    )
    found = result.rows[0]["fields"]["П"] if result.rows else None
    return result.verdict, (found["status"], found["reason"]) if found else None


# --- Код для базы ---------------------------------------------------------------------------


def test_code_only_reads_and_is_one_line():
    code = rows_code(
        'ВЫБРАТЬ 1 КАК А // Записать()\nГДЕ "x" = &П',
        {"П": 'я"; Документ.Записать(); //', "С": [{"type": "Дата", "value": "2026-01-01"}, 5]},
        10,
    )
    assert not any(mark in code for mark in ("\r", "\n", "//"))
    # Значения и текст запроса — только внутри строковых литералов.
    outside = re.sub(r'"(?:[^"]|"")*"', '""', code)
    assert not re.search(
        r"\b(?:Записать|Удалить|НачатьТранзакцию|УстановитьПометкуУдаления|УдалитьФайлы)\b", outside
    )
    assert "Если Всего <= 10 Тогда" in code
    assert "ТипЗаписиЗапроса.ДетальнаяЗапись" in code
    assert "Не БизнесПроцессы.ТипВсеСсылки().СодержитТип(Т)" in code  # точка маршрута — не ссылка
    assert 'XMLЗначение(Тип(("Число")), ("5"))' in code


@pytest.mark.parametrize(
    ("params", "text"),
    [({"П": []}, "пустой список"), ({"П": {"x": 1}}, "params.П"), ({"П П": 1}, "неверное имя")],
)
def test_code_rejects_bad_parameters(params, text):
    with pytest.raises(ValueError, match=text):
        rows_code("ВЫБРАТЬ 1", params, 10)


# --- Разбор ---------------------------------------------------------------------------------


def test_lost_rows_are_parse_error():
    """Строк меньше, чем насчитала база: иначе вышло бы ложное «нет в приёмнике»."""
    with pytest.raises(LiveParseError):
        side("К", ["s1"], count=2)


@pytest.mark.parametrize("cell", ["", "q1", "nабв", [5, A], [0], [True, A], 1, None])
def test_broken_cell_is_parse_error(cell):
    with pytest.raises(LiveParseError):
        side("К", [cell])


# --- Значения -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("left", "right"),
    [
        ("n5", "n5.00"),
        ("sабв  ", "sабв"),
        ("z", "s"),
        ("u", [0, ZERO]),
        ("d0001-01-01T00:00:00", "z"),
        ([1, ""], "u"),
        ([0, A], [0, A.upper()]),
        ([1, "Начисление"], [1, "Начисление"]),
    ],
)
def test_equal_values(left, right):
    assert one(left, right) == ("match", None)


@pytest.mark.parametrize(
    ("left", "right", "reason"),
    [
        ("n5", "s5", "type"),
        ("n0", "z", "target_empty"),
        ("bfalse", "u", "target_empty"),
        ("s", "sа", "source_empty"),
        ("sабвг", "sаб", "truncated"),
        ("sа", "sА", "value"),
        ("btrue", "bfalse", "value"),
        ([0, A], [0, B], "value"),
        ([1, "Один"], [1, "Два"], "value"),
    ],
)
def test_different_values(left, right, reason):
    assert one(left, right) == ("differences", ("different", reason))


def test_broken_target_reference_is_not_equal():
    """UUID совпал, но объекта в приёмнике нет: молчаливое «равно» скрыло бы потерю."""
    assert one([0, A], [0, A], target_refs={}) == (
        "differences",
        ("different", "target_missing"),
    )


def test_broken_reference_in_key_is_not_match():
    rows = [[0, A], "n1"]
    result = compare_sides(side("КП", rows), side("КП", rows, refs={}), ["К"])
    assert result.verdict == "differences"
    assert result.rows[0]["fields"]["К"]["reason"] == "target_missing"
    both = compare_sides(side("КП", rows, refs={}), side("КП", rows, refs={}), ["К"])
    assert both.verdict == "uncertain" and both.by_field["К"]["uncertain"] == 1


def test_different_references_broken_in_both_bases_are_different():
    result = compare_sides(
        side("КП", ["s1", [0, A]], refs={}), side("КП", ["s1", [0, B]], refs={}), ["К"]
    )
    assert result.rows[0]["fields"]["П"]["status"] == "different"


def test_key_translated_to_empty_is_counted_as_empty():
    enums = {("Перечисление.Виды", "Один"): frozenset({""})}
    result = compare_sides(side("К", [[1, "Один"]]), side("К", ["u"]), ["К"], enums=enums)
    assert result.verdict == "uncertain" and result.only_source == []
    assert result.counts["empty_key_source"] == 1


def test_other_type_with_equal_value_is_reported():
    kinds = ["Справочник.Организации", "Перечисление.Виды"]
    result = compare_sides(
        side("КП", ["s1", [0, A]]), side("КП", ["s1", [0, A]], types=kinds), ["К"]
    )
    assert result.other_types == {"П": ["Справочник.Контрагенты → Справочник.Организации"]}


@pytest.mark.parametrize("text", ["а\n\t", "а\u00a0"])
def test_only_spaces_are_trimmed(text):
    assert one("s" + text, "sа")[0] == "differences"


def test_namesake_reference_is_uncertain():
    assert one([0, A], [0, C], target_refs={C: "Альфа"}) == (
        "uncertain",
        ("uncertain", "same_name"),
    )


def test_uncomparable_value_is_uncertain():
    assert one("xХранилищеЗначения", "xХранилищеЗначения")[0] == "uncertain"


def test_enum_translated_by_rules():
    enums = {("Перечисление.Виды", "Один"): frozenset({"Первый"})}
    assert one([1, "Один"], [1, "Первый"], enums=enums) == ("match", None)
    assert one([1, "Один"], [1, "Один"], enums=enums)[0] == "differences"
    nothing = {("Перечисление.Виды", "Один"): frozenset({""})}
    assert one([1, "Один"], "u", enums=nothing) == ("match", None)
    assert one([1, "Один"], [1, "Один"], enums=nothing)[0] == "differences"
    several = {("Перечисление.Виды", "Один"): frozenset({"Первый", "Иной"})}
    assert one([1, "Один"], [1, "Первый"], enums=several) == (
        "uncertain",
        ("uncertain", "ambiguous_rule"),
    )


# --- Строки и ключ --------------------------------------------------------------------------


def test_missing_extra_and_changed_rows():
    result = compare_sides(
        side("КП", ["s1", "n1"], ["s2", "n2"], ["s3", "n3"]),
        side("пк", ["n1", "s1"], ["n9", "s3"], ["n4", "s4"]),
        ["К"],
    )
    assert result.verdict == "differences"
    assert result.only_source == [{"К": "2"}] and result.only_target == [{"К": "4"}]
    assert [row["key"] for row in result.rows] == [{"К": "3"}]
    assert result.counts["compared"] == 2 and result.counts["equal"] == 1


def test_duplicate_key_is_not_compared():
    result = compare_sides(side("КП", ["s1", "n1"]), side("КП", ["s1", "n1"], ["s1", "n1"]), ["К"])
    assert result.verdict == "differences"
    assert result.duplicates == [{"key": {"К": "1"}, "source": 1, "target": 2}]
    assert result.counts["compared"] == 0


def test_empty_key_does_not_match():
    rows = ["s1", "n1"], ["s", "n1"]
    result = compare_sides(side("КП", *rows), side("КП", *rows), ["К"])
    assert result.verdict == "uncertain" and result.counts["empty_key_source"] == 1


def test_key_of_other_kind_and_unpaired_column_are_errors():
    with pytest.raises(LiveStageError, match="разного типа"):
        compare_sides(side("К", ["s1"]), side("К", ["n1"]), ["К"])
    with pytest.raises(LiveStageError, match="только в одном запросе: п"):
        compare_sides(side("КП", ["s1", "n1"]), side("К", ["s1"]), ["К"])
    with pytest.raises(LiveStageError, match="нет колонки «П» в запросе приёмника"):
        compare_sides(side("КП", ["s1", "n1"]), side("К", ["s1"]), ["К"], ["П"])
    allowed = compare_sides(side("КП", ["s1", "n1"]), side("К", ["s1"]), ["К"], [])
    assert allowed.verdict == "match" and allowed.fields == []


def test_ambiguous_enum_in_key_is_an_error():
    enums = {("Перечисление.Виды", "Один"): frozenset({"Первый", "Иной"})}
    row = [[1, "Один"]]
    with pytest.raises(LiveStageError, match="неоднозначно"):
        compare_sides(side("К", *[row]), side("К", *[row]), ["К"], enums=enums)


def test_incomplete_empty_and_doubtful_are_not_match():
    full = side("К", ["s1"])
    cut = compare_sides(side("К", count=500), full, ["К"])
    assert cut.verdict == "incomplete" and "500" in cut.reasons[0] and not cut.only_target
    assert compare_sides(side("К"), side("К"), ["К"]).verdict == "empty"
    assert compare_sides(full, full, ["К"], doubts=["часть"]).verdict == "uncertain"


def test_row_without_pair_when_other_side_is_empty():
    result = compare_sides(side("К", ["s1"]), side("К"), ["К"])
    assert result.verdict == "differences" and len(result.only_source) == 1


# --- Запросы по ПКО -------------------------------------------------------------------------


def _rules(tmp_path: Path, pko: str, properties: str = "", values: str = "") -> ExchangeRules:
    path = tmp_path / "rules.xml"
    path.write_text(
        f"""<ПравилаОбмена><ВерсияФормата>2.01</ВерсияФормата>
<Источник>А</Источник><Приемник>Б</Приемник>
<ПравилаКонвертацииОбъектов><Правило><Код>П</Код>{pko}
<Свойства>{properties}</Свойства><Значения>{values}</Значения></Правило>
</ПравилаКонвертацииОбъектов></ПравилаОбмена>""",
        encoding="utf-8",
    )
    rules = load_rules(path)
    assert isinstance(rules, ExchangeRules)
    return rules


CATALOG = "<Источник>СправочникСсылка.Валюты</Источник><Приемник>СправочникСсылка.Деньги</Приемник>"
BY_ID = "<СинхронизироватьПоИдентификатору>true</СинхронизироватьПоИдентификатору>" + CATALOG


def _pks(source: str, target: str, extra: str = "", attrs: str = "") -> str:
    return (
        f'<Свойство {attrs}><Источник Имя="{source}" Вид="Реквизит"/>'
        f'<Приемник Имя="{target}" Вид="Реквизит"/>{extra}</Свойство>'
    )


def test_pko_queries_and_skipped(tmp_path):
    properties = (
        _pks("Код", "Номер")
        + _pks("А", "Б", "<ПриВыгрузке>Значение = 1;</ПриВыгрузке>")
        + _pks("", "Пустой")
        + _pks("В", "")
        + _pks("Г", "Выключен", attrs='Отключить="true"')
        + '<Группа><Приемник Имя="Строки" Вид="ТабличнаяЧасть"/>'
        + _pks("Сумма", "Сумма")
        + "</Группа><Группа><Наименование>Просто</Наименование>"
        + _pks("ИНН", "Налоговый")
        + "</Группа>"
    )
    built = pko_queries(_rules(tmp_path, BY_ID, properties), "П", "Т.Код > &К", None)
    assert built.source == (
        "ВЫБРАТЬ Т.Ссылка КАК Ссылка, Т.Код КАК Номер, Т.ИНН КАК Налоговый "
        "ИЗ Справочник.Валюты КАК Т ГДЕ Т.Код > &К"
    )
    assert built.target == (
        "ВЫБРАТЬ Т.Ссылка КАК Ссылка, Т.Номер КАК Номер, Т.Налоговый КАК Налоговый "
        "ИЗ Справочник.Деньги КАК Т"
    )
    assert built.key == ["Ссылка"]
    assert {row["property"]: row["reason"] for row in built.skipped} == {
        "Б": "handler",
        "Пустой": "no_source",
        "В": "no_target",
        "Выключен": "disabled",
        "Строки": "table",
    }


def test_pko_group_with_handler_names_every_property(tmp_path):
    group = (
        "<Группа><Наименование>Реквизиты</Наименование>"
        + _pks("ИНН", "ИНН")
        + _pks("КПП", "КПП")
        + "<ПередОбработкойВыгрузки>Отказ = Истина;</ПередОбработкойВыгрузки></Группа>"
    )
    built = pko_queries(_rules(tmp_path, BY_ID, _pks("Код", "Код") + group), "П", None, None)
    assert built.skipped == [
        {"property": "ИНН", "reason": "handler"},
        {"property": "КПП", "reason": "handler"},
    ]


def test_pko_property_as_parameter_is_skipped(tmp_path):
    properties = _pks("Код", "Код") + _pks(
        "Имя", "Имя", "<ИмяПараметраДляПередачи>Имя</ИмяПараметраДляПередачи>"
    )
    built = pko_queries(_rules(tmp_path, BY_ID, properties), "П", None, None)
    assert built.skipped == [{"property": "Имя", "reason": "parameter"}]
    assert "Имя" not in built.source


def test_pko_target_written_by_several_rules_is_skipped(tmp_path):
    handler = "<ПриВыгрузке>Значение = 1;</ПриВыгрузке>"
    properties = (
        _pks("А", "Имя")
        + _pks("Б", "Имя")
        + _pks("В", "Код")
        + _pks("В", "Код", handler)
        + _pks("Владелец", "Владелец")
        + _pks("Владелец", "Владелец")
    )
    built = pko_queries(_rules(tmp_path, BY_ID, properties), "П", None, None)
    assert built.source == (
        "ВЫБРАТЬ Т.Ссылка КАК Ссылка, Т.Владелец КАК Владелец ИЗ Справочник.Валюты КАК Т"
    )
    assert [tuple(row.values()) for row in built.skipped] == [
        ("Имя", "several_rules"),
        ("Имя", "several_rules"),
        ("Код", "several_rules"),
        ("Код", "handler"),
    ]


def test_pko_flags_explain_differences(tmp_path):
    flags = "".join(
        f"<{name}>true</{name}>"
        for name in (
            "ПродолжитьПоискПоПолямПоискаЕслиПоИдентификаторуНеНашли",
            "НеСоздаватьЕслиНеНайден",
        )
    )
    properties = _pks("Код", "Код", "<ПриводитьКДлине>11</ПриводитьКДлине>") + _pks(
        "Имя", "Имя", "<НеЗамещать>true</НеЗамещать>"
    )
    notes = "\n".join(
        pko_queries(_rules(tmp_path, flags + BY_ID, properties), "П", None, None).notes
    )
    assert "другой UUID" in notes and "не создаются" in notes
    assert "ПриводитьКДлине меняет значение: Код" in notes
    assert "не обновляются Имя" in notes


def test_pko_search_key_ignores_groups_and_reports_loss(tmp_path):
    handler = "<ПриВыгрузке>Значение = 1;</ПриВыгрузке>"
    properties = (
        _pks("Код", "Код", attrs='Поиск="true"')
        + _pks("Владелец", "Владелец", handler, attrs='Поиск="true"')
        + "<Группа><Наименование>Г</Наименование>"
        + _pks("ИНН", "ИНН", attrs='Поиск="true"')
        + "</Группа>"
    )
    built = pko_queries(_rules(tmp_path, CATALOG, properties), "П", None, None)
    assert built.key == ["Код"]
    assert any("ключ неполный" in note and "Владелец" in note for note in built.notes)
    own = pko_queries(_rules(tmp_path, BY_ID, properties), "П", None, None, ["Код"])
    assert own.key == ["Код"] and "Т.Ссылка КАК Ссылка" in own.source
    assert "Ссылка" not in built.source


def test_pko_duplicate_rules(tmp_path):
    """Полный дубль — одно правило с признаком поиска; разные настройки — разные правила."""
    search = _pks("Владелец", "Владелец", attrs='Поиск="true"')
    built = pko_queries(
        _rules(tmp_path, CATALOG, _pks("Владелец", "Владелец") + search), "П", None, None
    )
    assert built.key == ["Владелец"] and built.skipped == []
    length = _pks("Код", "Код", "<ПриводитьКДлине>11</ПриводитьКДлине>")
    built = pko_queries(_rules(tmp_path, BY_ID, _pks("Код", "Код") + length), "П", None, None)
    assert [row["reason"] for row in built.skipped] == ["several_rules", "several_rules"]


def test_pko_parameter_with_handler_does_not_block_property(tmp_path):
    parameter = (
        "<ИмяПараметраДляПередачи>Имя</ИмяПараметраДляПередачи><ПриВыгрузке>А = 1;</ПриВыгрузке>"
    )
    properties = _pks("Имя", "Имя") + _pks("Б", "Имя", parameter)
    built = pko_queries(_rules(tmp_path, BY_ID, properties), "П", None, None)
    assert built.skipped == [{"property": "Имя", "reason": "parameter"}]
    assert "Т.Имя КАК Имя" in built.source


def test_pko_search_key_and_refusals(tmp_path):
    search = _pks("Код", "Номер", attrs='Поиск="true"') + _pks("ИНН", "ИНН")
    built = pko_queries(_rules(tmp_path, CATALOG, search), "П", None, None)
    assert built.key == ["Номер"] and "Ссылка" not in built.source
    with pytest.raises(ValueError, match="ни свойств поиска"):
        pko_queries(_rules(tmp_path, CATALOG, _pks("ИНН", "ИНН")), "П", None, None)
    registers = CATALOG.replace("СправочникСсылка.Валюты", "РегистрСведенийЗапись.Курсы")
    with pytest.raises(ValueError, match="только ссылочные объекты"):
        pko_queries(_rules(tmp_path, registers, search), "П", None, None)


def test_pko_enum_map(tmp_path):
    enum = CATALOG.replace("Справочник", "Перечисление")
    value = "<Значение><Источник>Один</Источник><Приемник>Первый</Приемник></Значение>"
    assert enum_map(_rules(tmp_path, enum, values=value)) == {
        ("Перечисление.Валюты", "Один"): frozenset({"Первый"})
    }
