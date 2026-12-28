"""Старая БСП исполняет текст обработчиков из правил, новая — процедуры обработок конфигурации."""

import shutil
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from kd_rules_mcp.kd2.rules_io import load_exchange_rules
from kd_rules_mcp.structures import db
from kd_rules_mcp.structures.handler_modules import (
    ABSENT,
    MODULE,
    TEXT,
    UNKNOWN,
    HandlerModules,
    body_fingerprint,
    read_handler_modules,
    read_routines,
)
from kd_rules_mcp.structures.store import StructureStore
from kd_rules_mcp.validation.exchange_plan import (
    COMMON_PROCEDURES,
    PVD_RULE_VARIABLE,
    check_exchange_plan,
)
from kd_rules_mcp.validation.handler_modules import (
    MODULE_MISSING,
    MODULE_PROCEDURE,
    MODULE_TEXT,
)
from kd_rules_mcp.validation.report import ValidationReport
from tests.test_validation_exchange_plan import exchange, pko, pks

DUMP = Path(__file__).parent / "data" / "xmldump"
ITEMS = "СправочникСсылка.Номенклатура"
EXECUTOR = "КонвертацияОбъектовИнформационныхБаз"
OLD = """Процедура Выгрузить()
	Если ОтладкаОбработчиковВыгрузки Тогда
		ВыполнитьОбработчик_ПКО_ПередВыгрузкойОбъекта(ПКО);
	Иначе
		Выполнить(ПКО.ПередВыгрузкой);
	КонецЕсли;
КонецПроцедуры
Процедура ВыполнитьОбработчик_ПКО_ПередВыгрузкойОбъекта(ПКО)
	ОбщегоНазначения.ВыполнитьМетодОбъекта(
		ОбработкаВыгрузки, ПКО.ИмяОбработчикаПередВыгрузкой, ПараметрыОбработчика);
КонецПроцедуры
"""
NEW = OLD.replace("Выполнить(ПКО.ПередВыгрузкой);", "// Выполнить(ПКО.ПередВыгрузкой);")
BEFORE = "ПКО_Товары_ПередВыгрузкойОбъекта"


def procedure(name: str, body: str, note: str = "") -> str:
    return (
        f"{note}Процедура {name}(ФайлОбмена, Отказ = Ложь) Экспорт\n\n\t{body}\n\nКонецПроцедуры\n"
    )


def processor(root: Path, name: str, text: str) -> None:
    folder = root / "DataProcessors"
    (folder / name / "Ext").mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.xml").write_text("<MetaDataObject/>", encoding="utf-8")
    (folder / name / "Ext" / "ObjectModule.bsl").write_text(text, encoding="utf-8-sig")


def rules_xml(events: str = "", *, pvd: str = "", algorithms: str = "", head: str = "") -> bytes:
    return exchange(
        pko("Товары", ITEMS, ITEMS, pks("Артикул", "Артикул"), extra=events),
        pvd,
        algorithms=algorithms,
        events=head,
    )


Build = Callable[..., sqlite3.Connection]


@pytest.fixture
def build(tmp_path: Path) -> Iterator[Build]:
    """Структура выгрузки с исполнителем и обработками; план обмена в ней один — «Обмен»."""
    opened: list[sqlite3.Connection] = []

    def make(executor: str | None, processors: dict[str, str] | None = None) -> sqlite3.Connection:
        number = len(opened)
        root = tmp_path / f"dump{number}"
        shutil.copytree(DUMP / "main", root)
        if executor is not None:
            processor(root, EXECUTOR, executor)
        for name, text in (processors or {}).items():
            processor(root, name, text)
        store = StructureStore(tmp_path / "cache")
        store.load_xml(f"s{number}", root)
        opened.append(store.open(f"s{number}"))
        return opened[-1]

    yield make
    for connection in opened:
        connection.close()


def check(
    xml: bytes, source: sqlite3.Connection | None, target: sqlite3.Connection | None
) -> ValidationReport:
    return check_exchange_plan(load_exchange_rules(xml), source, target)


def found(report: ValidationReport) -> list[tuple[str, str]]:
    checks = (MODULE_MISSING, MODULE_PROCEDURE, MODULE_TEXT)
    return [(item.check, item.address) for item in report.issues if item.check in checks]


def skipped(report: ValidationReport) -> list[str]:
    return [item.reason for item in report.skipped if item.check == MODULE_PROCEDURE]


@pytest.mark.parametrize(
    ("executor", "mode"),
    [(OLD, TEXT), (NEW, MODULE), ("Процедура Иное()\nКонецПроцедуры\n", UNKNOWN), (None, ABSENT)],
)
def test_mode_is_read_from_code_not_from_version(tmp_path: Path, executor, mode) -> None:
    if executor is not None:
        processor(tmp_path, EXECUTOR, executor)
    processor(tmp_path, "Обмен_Выгрузка", procedure(BEFORE, "Отказ = Истина;"))
    result = read_handler_modules([tmp_path])
    assert result.mode == mode
    assert (result.processor("Обмен_Выгрузка") is not None) == (mode == MODULE)


BODY = "<ПередВыгрузкой>Отказ = Истина;</ПередВыгрузкой>"


def test_old_executor_runs_rule_text_and_gives_no_issue(build: Build) -> None:
    old = build(OLD)
    report = check(rules_xml(BODY), old, old)
    assert found(report) == [] and skipped(report) == []


def test_new_executor_reports_missing_processor_procedure_and_other_text(build: Build) -> None:
    xml = rules_xml(BODY)
    assert found(check(xml, build(NEW), None)) == [(MODULE_MISSING, "Конвертация")]
    # Обработка создаётся до первого события: без неё обмен стоит и у правил без обработчиков.
    assert found(check(rules_xml(), build(NEW), None)) == [(MODULE_MISSING, "Конвертация")]
    other = build(NEW, {"Обмен_Выгрузка": procedure("ПКО_Иное_ПередВыгрузкойОбъекта", "")})
    assert found(check(xml, other, None)) == [(MODULE_PROCEDURE, "ПКО «Товары»")]
    changed = build(NEW, {"Обмен_Выгрузка": procedure(BEFORE, "Отказ = Ложь;")})
    assert found(check(xml, changed, None)) == [(MODULE_TEXT, "ПКО «Товары»")]
    same = build(NEW, {"Обмен_Выгрузка": procedure(BEFORE, "отказ  =  Истина; // причина")})
    assert found(check(xml, same, None)) == []


def test_each_side_is_checked_by_its_own_executor(build: Build) -> None:
    """Пара разных сборок: загрузочное событие исполняет приёмник, выгрузочное — источник."""
    xml = rules_xml(BODY + "<ПослеЗагрузки>Объект.Артикул = 1;</ПослеЗагрузки>")
    old, new = build(OLD), build(NEW, {"Обмен_Загрузка": "", "Обмен_Выгрузка": ""})
    received = check(xml, old, new)
    assert [
        item.message.split("»")[0] for item in received.issues if item.check == MODULE_PROCEDURE
    ] == ["«ПослеЗагрузки"]
    sent = check(xml, new, old)
    assert [
        item.message.split("»")[0] for item in sent.issues if item.check == MODULE_PROCEDURE
    ] == ["«ПередВыгрузкой"]


def test_algorithm_call_written_by_kd_as_procedure_call_is_same_text(build: Build) -> None:
    xml = rules_xml(
        "<ПередВыгрузкой>Выполнить(Алгоритмы.Общий);</ПередВыгрузкой>",
        algorithms='<Алгоритм Имя="Общий"><Текст>Отказ = Истина;</Текст>'
        "<Параметры>Отказ</Параметры></Алгоритм>",
    )
    as_call = build(NEW, {"Обмен_Выгрузка": procedure(BEFORE, "Общий (Отказ);")})
    as_text = build(NEW, {"Обмен_Выгрузка": procedure(BEFORE, "Выполнить(Алгоритмы.Общий);")})
    assert found(check(xml, as_call, None)) == found(check(xml, as_text, None)) == []


def test_disabled_rule_is_not_reported(build: Build) -> None:
    empty = build(NEW, {"Обмен_Выгрузка": ""})
    disabled = exchange(pko("Товары", ITEMS, ITEMS, extra=BODY, attrs=' Отключить="true"'))
    assert found(check(disabled, empty, None)) == []
    assert found(check(rules_xml(BODY), empty, None)) == [(MODULE_PROCEDURE, "ПКО «Товары»")]


def test_unknown_mode_and_unknown_plan_are_skipped_with_reason(build: Build, tmp_path) -> None:
    xml = rules_xml(BODY)
    unknown = check(xml, build("Процедура Иное()\nКонецПроцедуры\n"), None)
    assert "не опознан" in skipped(unknown)[0]
    with closing(db.create(tmp_path / "old.sqlite")) as legacy:
        assert "MD83Exp" in skipped(check(xml, legacy, None))[0]
    named = check_exchange_plan(load_exchange_rules(xml), build(NEW), None, "НетТакогоПлана")
    assert "план" in skipped(named)[0]
    # Без обработчиков спрашивать нечего: пропуска нет.
    assert skipped(check(rules_xml(), build("Процедура Иное()\nКонецПроцедуры\n"), None)) == []


def test_module_variables_exist_only_in_module_mode(build: Build) -> None:
    """`Правило` и `ОбщиеПроцедурыФункции` — ошибка для старой БСП и рабочий код для новой."""
    text = "ОбщиеПроцедурыФункции.ВыгрузитьПоПравилу(Правило);"
    pvd = (
        "<Правило><Код>В</Код><КодПравилаКонвертации>Товары</КодПравилаКонвертации>"
        f"<ПередОбработкойПравила>{text}</ПередОбработкойПравила></Правило>"
    )
    module = procedure("ПВД_В_ПередОбработкойПравила", text)
    old = {item.check for item in check(rules_xml(pvd=pvd), build(OLD), None).issues}
    new = check(rules_xml(pvd=pvd), build(NEW, {"Обмен_Выгрузка": module}), None)
    assert {PVD_RULE_VARIABLE, COMMON_PROCEDURES} <= old
    assert not {PVD_RULE_VARIABLE, COMMON_PROCEDURES} & {item.check for item in new.issues}
    assert found(new) == []


def test_extension_adds_and_replaces_procedures(tmp_path: Path) -> None:
    base, extension = tmp_path / "base", tmp_path / "ext"
    processor(base, EXECUTOR, NEW)
    processor(base, "Обмен_Выгрузка", procedure(BEFORE, "А = 1;") + procedure("ПВД_В", "Б = 1;"))
    processor(
        extension,
        "Обмен_Выгрузка",
        procedure("Расш_ПередВыгрузкой", "А = 2;", f'&Вместо("{BEFORE}")\n')
        + procedure("Расш_ПВД", "В = 1;", '&После("ПВД_В")\n')
        + procedure("ПКО_Новое_ПередВыгрузкойОбъекта", "Г = 1;"),
    )
    procedures = read_handler_modules([base, extension]).processor("Обмен_Выгрузка")
    assert procedures == {
        BEFORE.casefold(): body_fingerprint("А = 2;"),
        "пвд_в": body_fingerprint("Б = 1;"),
        "пко_новое_передвыгрузкойобъекта": body_fingerprint("Г = 1;"),
    }


def test_change_and_validate_drops_deleted_lines() -> None:
    text = (
        '&ИзменениеИКонтроль("ПВД_В")\nПроцедура Расш_ПВД()\n#Удаление\n\tА = 1;\n#КонецУдаления\n'
        "#Вставка\n\tА = 2;\n#КонецВставки\nКонецПроцедуры\n"
    )
    (item,) = read_routines(text)
    assert item.replaces == "ПВД_В"
    assert body_fingerprint(item.body) == body_fingerprint("А = 2;")


def test_extension_that_changes_dispatch_makes_mode_unknown(tmp_path: Path) -> None:
    base, extension = tmp_path / "base", tmp_path / "ext"
    processor(base, EXECUTOR, NEW)
    note = '&Вместо("ВыполнитьОбработчик_ПКО_ПередВыгрузкойОбъекта")\n'
    code = f"{note}Процедура Расш_Вызов(ПКО)\n\tВыполнить(ПКО.ПередВыгрузкой);\nКонецПроцедуры\n"
    processor(extension, EXECUTOR, code)
    assert read_handler_modules([base, extension]).mode == UNKNOWN


def test_fingerprint_ignores_layout_but_not_literals() -> None:
    text = 'Запрос.Текст = "ВЫБРАТЬ\n|\tА ИЗ Б";'
    assert body_fingerprint(text) == body_fingerprint(
        '\tзапрос.Текст="ВЫБРАТЬ\r\n\t|\tА ИЗ Б"; // х'
    )
    assert body_fingerprint(text) != body_fingerprint(text.replace("ИЗ Б", "ИЗ б"))


def test_comments_and_literals_do_not_break_routine_boundaries() -> None:
    text = (
        "// Процедура Мнимая()\n"
        'Функция Первая(А = ")", Б) Экспорт\n\tВозврат "\n|КонецФункции";\nКонецФункции\n'
        "Процедура Вторая()\nКонецПроцедуры"
    )
    first, second = read_routines(text)
    assert (first.name, first.exported, second.name, second.exported) == (
        "Первая",
        True,
        "Вторая",
        False,
    )
    assert "|КонецФункции" in first.body


def test_meta_round_trip() -> None:
    value = HandlerModules(MODULE, {"обмен_выгрузка": {"пвд_в": "1"}})
    assert HandlerModules.load({"kd2_handlers": value.dump()}) == value
    assert HandlerModules.load({}) is None
