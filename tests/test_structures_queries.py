"""Запросы к структуре и сравнение структур (задача 3.4, спецификация `metadata-structures`)."""

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from kd_rules_mcp.structures import db
from kd_rules_mcp.structures.queries import (
    MAX_LIMIT,
    NotFound,
    Page,
    compare_structures,
    describe_object,
    exchange_plan_autoregistration,
    exchange_plan_content,
    find_object,
    list_objects,
    object_values,
    read_object_card,
)
from kd_rules_mcp.structures.store import StructureStore

SMALL = Path(__file__).parent / "data" / "md83exp_small.xml"
NUMBER_TYPE = b"a0000000-0000-0000-0000-000000000002"
STRING_TYPE = b"a0000000-0000-0000-0000-000000000001"
QTY_REF = b"a0000000-0000-0000-0000-000000000114"
NAME_REF = b"a0000000-0000-0000-0000-000000000121"
CATALOG_REF = b"a0000000-0000-0000-0000-000000000021"
MISSING_REF = b"a0000000-0000-0000-0000-000000000998"


@pytest.fixture
def connection(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    store = StructureStore(tmp_path / "cache")
    store.load_md83exp("small", SMALL)
    opened = store.open("small")
    yield opened
    opened.close()


def test_list_objects_orders_by_full_name_and_skips_stubs(connection: sqlite3.Connection) -> None:
    page = list_objects(connection, limit=MAX_LIMIT)
    assert page.total == 5
    assert page.offset == 0
    assert not page.has_more
    assert [item["name"] for item in page.items] == [
        "Документ.Заказ",
        "Перечисление.ВидыОпераций",
        "ПланОбмена.Обмен",
        "РегистрНакопления.Остатки",
        "Справочник.Валюты",
    ]
    assert page.items[-1]["type_name"] == "СправочникСсылка.Валюты"
    assert list_objects(connection, text="булево").total == 0
    assert list_objects(connection, text="документы").total == 0


def test_list_objects_filters_kind_and_casefolded_text(connection: sqlite3.Connection) -> None:
    page = list_objects(connection, kind="Справочник", text="ВАЛ")
    assert [item["name"] for item in page.items] == ["Справочник.Валюты"]
    assert list_objects(connection, kind="Документ", text="валют").total == 0


def test_synonym_search_ignores_cyrillic_case(tmp_path: Path) -> None:
    store = StructureStore(tmp_path / "cache")
    store.load_md83exp("small", SMALL)
    writable = sqlite3.connect(store.path("small"))
    writable.execute(
        "UPDATE objects SET synonym = ? WHERE type_name = ?",
        ("Денежные единицы", "СправочникСсылка.Валюты"),
    )
    writable.commit()
    writable.close()
    connection = store.open("small")
    try:
        page = list_objects(connection, text="ДЕНЕЖНЫЕ")
        assert [item["name"] for item in page.items] == ["Справочник.Валюты"]
        assert page.items[0]["synonym"] == "Денежные единицы"
    finally:
        connection.close()


def test_page_window_reports_total_has_more_and_clips_limit(
    connection: sqlite3.Connection,
) -> None:
    first = list_objects(connection, offset=0, limit=2)
    assert first.total == 5
    assert len(first.items) == 2
    assert first.has_more
    assert first.items[0]["name"] == "Документ.Заказ"
    last = list_objects(connection, offset=4, limit=2)
    assert len(last.items) == 1
    assert not last.has_more
    beyond = list_objects(connection, offset=100, limit=10)
    assert beyond.items == []
    assert not beyond.has_more
    clipped = list_objects(connection, limit=10_000)
    assert clipped.limit == MAX_LIMIT
    assert len(clipped.items) == 5


@pytest.mark.parametrize(
    ("offset", "limit", "match"),
    [(-1, 50, "отрицательным"), (0, 0, "не меньше 1"), (0, -5, "не меньше 1")],
)
def test_page_window_rejects_bad_bounds(
    connection: sqlite3.Connection, offset: int, limit: int, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        list_objects(connection, offset=offset, limit=limit)
    with pytest.raises(ValueError, match=match):
        describe_object(connection, "Документ.Заказ", offset=offset, limit=limit)


def test_describe_document_tree_and_type_name(connection: sqlite3.Connection) -> None:
    described = describe_object(connection, "ДокументСсылка.Заказ")
    assert isinstance(described, dict)
    assert described["name"] == "Документ.Заказ"
    assert described["type_name"] == "ДокументСсылка.Заказ"
    assert described["kind"] == "Документ"
    assert described["attrs"]["Иерархический"] == "false"
    page = described["properties"]
    assert isinstance(page, Page)
    assert page.total == 9
    assert not page.has_more
    by_path = {item["path"]: item for item in page.items}
    assert [item["path"] for item in page.items[:3]] == ["Дата", "Валюта", "Контрагент"]
    goods = by_path["Товары"]
    assert goods["kind"] == "ТабличнаяЧасть"
    assert goods["is_group"] is True
    assert goods["types"] == []
    assert goods["qualifiers"] == {}
    quantity = by_path["Товары.Количество"]
    assert quantity["types"] == ["Число"]
    assert quantity["qualifiers"] == {"number_length": 15, "number_precision": 3}
    assert by_path["Товары.Вид"]["types"] == ["ПеречислениеСсылка.ВидыОпераций"]
    counterparty = by_path["Контрагент"]
    assert counterparty["types"] == sorted(["Строка", "СправочникСсылка.Валюты"])
    assert counterparty["qualifiers"] == {"string_length": 50}
    assert "unresolved" not in counterparty
    movement = by_path["Остатки"]
    assert movement["kind"] == "НаборДвиженийРегистраНакопления"
    assert movement["is_group"] is True
    assert by_path["Остатки.Валюта"]["kind"] == "Измерение"
    assert by_path["Остатки.Валюта"]["types"] == ["СправочникСсылка.Валюты"]
    assert by_path["Остатки.Сумма"]["kind"] == "Ресурс"


def test_describe_properties_are_paged(connection: sqlite3.Connection) -> None:
    described = describe_object(connection, "Документ.Заказ", limit=4)
    assert isinstance(described, dict)
    page = described["properties"]
    assert page.total == 9
    assert len(page.items) == 4
    assert page.has_more
    described = describe_object(connection, "Документ.Заказ", limit=10_000)
    assert isinstance(described, dict)
    assert described["properties"].limit == MAX_LIMIT


def test_missing_object_suggests_same_kind(connection: sqlite3.Connection) -> None:
    missed = describe_object(connection, "Справочник.Валюта")
    assert isinstance(missed, NotFound)
    assert missed.suggestions == ["Справочник.Валюты"]
    assert len(missed.suggestions) <= 5
    assert missed.message == "Объект «Справочник.Валюта» не найден; похожие: Справочник.Валюты"
    by_type = object_values(connection, "СправочникСсылка.Валюта")
    assert isinstance(by_type, NotFound)
    assert by_type.suggestions == ["Справочник.Валюты"]
    other_kind = describe_object(connection, "Справочник.Заказ")
    assert isinstance(other_kind, NotFound)
    assert all(name.startswith("Справочник.") for name in other_kind.suggestions)
    assert "Документ.Заказ" not in other_kind.suggestions
    assert isinstance(describe_object(connection, "Число"), NotFound)
    assert isinstance(describe_object(connection, "Справочники"), NotFound)


def test_bare_name_finds_the_only_object(connection: sqlite3.Connection) -> None:
    found = describe_object(connection, "Заказ")
    assert isinstance(found, dict)
    assert found["name"] == "Документ.Заказ"
    missed = describe_object(connection, "Валют")
    assert isinstance(missed, NotFound)
    assert "Справочник.Валюты" in missed.suggestions


def test_bare_name_with_several_objects_lists_full_names(tmp_path: Path) -> None:
    connection = db.create(tmp_path / "names.sqlite")
    for kind in ("Справочник", "Документ"):
        connection.execute(
            "INSERT INTO objects (kind, name, type_name) VALUES (?, 'ФизическиеЛица', ?)",
            (kind, f"{kind}Ссылка.ФизическиеЛица"),
        )
    connection.commit()
    missed = find_object(connection, "ФизическиеЛица")
    assert isinstance(missed, NotFound)
    assert missed.suggestions == ["Документ.ФизическиеЛица", "Справочник.ФизическиеЛица"]
    assert "несколько объектов" in missed.message
    connection.close()


def test_object_values_keep_file_order(connection: sqlite3.Connection) -> None:
    page = object_values(connection, "ПеречислениеСсылка.ВидыОпераций", limit=1)
    assert isinstance(page, Page)
    assert page.total == 2
    assert page.has_more
    assert page.items == [{"name": "Приход", "synonym": "Приход", "predefined": True}]
    rest = object_values(connection, "Перечисление.ВидыОпераций", offset=1, limit=1)
    assert isinstance(rest, Page)
    assert rest.items[0]["name"] == "Расход"
    assert not rest.has_more
    empty = object_values(connection, "Справочник.Валюты")
    assert isinstance(empty, Page)
    assert empty.total == 0
    assert empty.items == []


def test_exchange_plan_content_includes_unresolved_type(connection: sqlite3.Connection) -> None:
    page = exchange_plan_content(connection, "ПланОбмена.Обмен")
    assert isinstance(page, Page)
    assert page.total == 2
    assert page.items[0] == {
        "name": "Валюты",
        "types": ["СправочникСсылка.Валюты"],
        "autoregistration": True,
        "registration_subscriptions": None,
    }
    assert page.items[1]["name"] == "ДокументыОрганизаций"
    assert page.items[1]["autoregistration"] is False
    assert page.items[1]["types"] == []
    assert page.items[1]["registration_subscriptions"] is None
    assert page.items[1]["unresolved"] == ["a0000000-0000-0000-0000-000000000999"]
    foreign = exchange_plan_content(connection, "Документ.Заказ")
    assert isinstance(foreign, NotFound)
    assert foreign.suggestions == []
    assert foreign.message == "Объект «Документ.Заказ» не является планом обмена"
    missed = exchange_plan_content(connection, "ПланОбмена.НетТакого")
    assert isinstance(missed, NotFound)
    assert "не найден" in missed.message


def test_exchange_plan_content_accepts_name_without_prefix(connection: sqlite3.Connection) -> None:
    full = exchange_plan_content(connection, "ПланОбмена.Обмен")
    bare = exchange_plan_content(connection, "Обмен")
    assert isinstance(full, Page)
    assert bare == full
    missed = exchange_plan_content(connection, "НетТакого")
    assert isinstance(missed, NotFound)
    assert missed.name == "НетТакого"
    assert missed.message.startswith("Объект «НетТакого» не найден")


def test_compare_identical_structure_is_empty(connection: sqlite3.Connection) -> None:
    diff = compare_structures(connection, connection)
    assert diff.counts() == {
        "added_objects": 0,
        "removed_objects": 0,
        "added_properties": 0,
        "removed_properties": 0,
        "changed_properties": 0,
        "added_values": 0,
        "removed_values": 0,
    }


def _replace_first_after(raw: bytes, anchor: bytes, old: bytes, new: bytes) -> bytes:
    start = raw.find(anchor)
    assert start != -1
    at = raw.find(old, start)
    assert at != -1
    return raw[:at] + new + raw[at + len(old) :]


def test_compare_sees_added_value_removed_property_and_changed_type(tmp_path: Path) -> None:
    """Новое значение перечисления, смена типа реквизита и удалённый реквизит."""
    raw = SMALL.read_bytes().replace("Расход".encode(), "Возврат".encode())
    raw = _replace_first_after(raw, QTY_REF, NUMBER_TYPE, STRING_TYPE)
    raw = _replace_first_after(raw, NAME_REF, CATALOG_REF, MISSING_REF)
    changed = tmp_path / "changed.xml"
    changed.write_bytes(raw)
    store = StructureStore(tmp_path / "cache")
    store.load_md83exp("old", SMALL)
    store.load_md83exp("new", changed)
    old = store.open("old")
    new = store.open("new")
    try:
        diff = compare_structures(old, new)
    finally:
        old.close()
        new.close()
    assert diff.added_objects == []
    assert diff.removed_objects == []
    assert diff.added_properties == []
    assert diff.removed_properties == ["Справочник.Валюты|Наименование|Свойство"]
    assert diff.added_values == ["Перечисление.ВидыОпераций|Возврат"]
    assert diff.removed_values == ["Перечисление.ВидыОпераций|Расход"]
    assert len(diff.changed_properties) == 1
    change = diff.changed_properties[0]
    assert change["key"] == "Документ.Заказ|Товары.Количество|Реквизит"
    assert change["old_types"] == ["Число"]
    assert change["new_types"] == ["Строка"]
    assert change["old_qualifiers"] == {"number_length": 15, "number_precision": 3}
    assert change["new_qualifiers"] == change["old_qualifiers"]
    assert diff.counts()["changed_properties"] == 1
    assert diff.counts()["removed_properties"] == 1


def _movement_document(path: Path, columns: list[tuple[str, str]]) -> sqlite3.Connection:
    """Документ с одноимёнными ТЧ и набором движений; `columns` — (вид родителя, тип) `Сумма`."""
    connection = db.create(path)
    connection.execute(
        "INSERT INTO objects (id, kind, name, type_name) VALUES "
        "(1, 'Документ', 'Приход', 'ДокументСсылка.Приход')"
    )
    connection.execute("INSERT INTO type_sets (id, types) VALUES (1, 'Число'), (2, 'Строка')")
    parents = {"ТабличнаяЧасть": 1, "НаборДвиженийРегистраНакопления": 2}
    connection.executemany(
        "INSERT INTO properties (id, object_id, kind, name, path, is_group) "
        "VALUES (?, 1, ?, 'Товары', 'Товары', 1)",
        [(row_id, kind) for kind, row_id in parents.items()],
    )
    connection.executemany(
        "INSERT INTO properties (object_id, parent_id, kind, name, path, type_set_id) "
        "VALUES (1, ?, 'Реквизит', 'Сумма', 'Товары.Сумма', ?)",
        [(parents[kind], {"Число": 1, "Строка": 2}[type_name]) for kind, type_name in columns],
    )
    # `compare_structures` читает строки по именам колонок.
    connection.row_factory = sqlite3.Row
    return connection


def test_compare_distinguishes_table_section_from_movements(tmp_path: Path) -> None:
    """Одноимённые реквизиты ТЧ и набора движений: удаление, смена типа и перенос видны."""
    table, movements = "ТабличнаяЧасть", "НаборДвиженийРегистраНакопления"
    key = "Документ.Приход|Товары.Сумма|Реквизит"
    both = _movement_document(tmp_path / "both.db", [(table, "Число"), (movements, "Число")])
    only_table = _movement_document(tmp_path / "table.db", [(table, "Число")])
    only_movements = _movement_document(tmp_path / "movements.db", [(movements, "Число")])
    retyped = _movement_document(tmp_path / "retyped.db", [(table, "Строка"), (movements, "Число")])
    table_retyped = _movement_document(tmp_path / "table_retyped.db", [(table, "Строка")])
    try:
        assert sum(compare_structures(both, both).counts().values()) == 0

        removed = compare_structures(both, only_movements)
        assert removed.removed_properties == [f"{key}|{table}"]
        assert removed.added_properties == [] and removed.changed_properties == []
        assert compare_structures(only_table, both).added_properties == [f"{key}|{movements}"]

        changed = compare_structures(both, retyped).changed_properties
        assert [(item["key"], item["new_types"]) for item in changed] == [
            (f"{key}|{table}", ["Строка"])
        ]

        moved = compare_structures(only_table, only_movements)
        assert moved.removed_properties == [f"{key}|{table}"]
        assert moved.added_properties == [f"{key}|{movements}"]

        # Без одноимённого свойства у другого родителя ключ прежний.
        plain = compare_structures(only_table, table_retyped).changed_properties
        assert [item["key"] for item in plain] == [key]
    finally:
        for connection in (both, only_table, only_movements, retyped, table_retyped):
            connection.close()


def test_full_object_card_matches_paged_describe(tmp_path: Path) -> None:
    """Свойства за пределом страницы, пустые строки типов и повтор пути совпадают со страницами."""
    connection = db.create(tmp_path / "wide.sqlite")
    connection.execute(
        "INSERT INTO objects (id, kind, name, type_name) VALUES "
        "(1, 'Документ', 'Длинный', 'ДокументСсылка.Длинный'),"
        "(2, 'ПланОбмена', 'Обмен', 'ПланОбменаСсылка.Обмен')"
    )
    connection.execute(
        "INSERT INTO type_sets (id, types) VALUES (1, ?), (2, ?)",
        ("Число\n\nСтрока", "СправочникСсылка.А"),
    )
    connection.executemany(
        "INSERT INTO properties (object_id, kind, name, path, is_group, type_set_id) "
        "VALUES (1, 'Реквизит', ?, ?, 0, 1)",
        [(f"П{index}", f"П{index}") for index in range(MAX_LIMIT)],
    )
    connection.execute(
        "INSERT INTO properties (object_id, kind, name, path, is_group, type_set_id, unresolved) "
        "VALUES (1, 'Реквизит', 'П0', 'П0', 0, 2, ?)",
        ("ХвостТип\n",),
    )
    for index in range(MAX_LIMIT + 1):
        connection.execute(
            "INSERT INTO properties (object_id, kind, name, path, autoregistration, unresolved) "
            "VALUES (2, 'ЭлементСоставаПланаОбмена', ?, ?, ?, ?)",
            (f"Э{index}", f"Э{index}", 1 if index == 0 else 0, f"СправочникСсылка.Имя{index}"),
        )
    connection.execute(
        "INSERT INTO properties (object_id, kind, name, path, autoregistration, unresolved) "
        "VALUES (2, 'ЭлементСоставаПланаОбмена', 'повтор', 'повтор', 0, 'СправочникСсылка.Имя0')"
    )
    connection.commit()
    connection.row_factory = sqlite3.Row

    paged: list[tuple[str, str, bool, tuple[str, ...], tuple[str, ...]]] = []
    offset = 0
    while True:
        described = describe_object(connection, "Документ.Длинный", offset=offset, limit=MAX_LIMIT)
        assert isinstance(described, dict)
        page = described["properties"]
        assert isinstance(page, Page)
        for item in page.items:
            unresolved = item.get("unresolved") or []
            paged.append(
                (
                    str(item["path"]),
                    str(item["kind"]),
                    bool(item["is_group"]),
                    tuple(item["types"]),
                    tuple(unresolved),
                )
            )
        if not page.has_more:
            break
        offset += len(page.items)
    card = read_object_card(connection, "Документ.Длинный")
    assert card is not None
    assert len(paged) == MAX_LIMIT + 1
    assert [
        (item.path, item.kind, item.is_group, item.types, item.unresolved)
        for item in card.properties
    ] == paged
    assert read_object_card(connection, "Документ.НетТакого") is None

    flags: dict[str, bool] = {}
    offset = 0
    while True:
        content = exchange_plan_content(
            connection, "ПланОбмена.Обмен", offset=offset, limit=MAX_LIMIT
        )
        assert isinstance(content, Page)
        for item in content.items:
            names = item["types"] or item.get("unresolved") or []
            for type_name in names:
                flags.setdefault(str(type_name), bool(item["autoregistration"]))
        if not content.has_more:
            break
        offset += len(content.items)
    assert len(flags) > MAX_LIMIT
    assert exchange_plan_autoregistration(connection, "ПланОбмена.Обмен") == flags
    assert flags["СправочникСсылка.Имя0"] is True
    connection.close()
