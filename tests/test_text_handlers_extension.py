"""Расширение, которое возвращает исполнение обработчиков из текста правил.

Расширения здесь придуманы: у них те же признаки, что у расширения фирмы «1С», но не его код.
"""

from pathlib import Path

import pytest

from kd_rules_mcp.errors import Kd2Error
from kd_rules_mcp.structures.handler_modules import (
    EXECUTOR_MODULE,
    MODULE,
    REGISTER_MODULE,
    TEXT,
    UNKNOWN,
    HandlerModules,
    read_handler_modules,
)
from kd_rules_mcp.validation.exchange_plan import PVD_RULE_VARIABLE
from tests.test_handler_modules import BODY, procedure, rules_xml
from tests.test_handlers_extension import Make, stand

__all__ = ["stand"]

HOOK_NAME = "ТекстПравил"
DISPATCH = """
Процедура ВыполнитьОбработчик_{0}(ПКО)
	ОбщегоНазначения.ВыполнитьМетодОбъекта(ОбработкаВыгрузки, ПКО.ИмяОбработчика{0}, П);
КонецПроцедуры
"""
BASE = """
Процедура Выгрузить(Знач Объект, ПКО, Режим = "а,б)") Экспорт
	ВыполнитьОбработчик_ПередВыгрузкой(ПКО);
	ВыполнитьОбработчик_ПослеВыгрузки(ПКО);
КонецПроцедуры

Функция Загрузить(ПКО)
	ВыполнитьОбработчик_ПослеЗагрузки(ПКО);
КонецФункции

Функция ИнициализироватьОбработки(ВызыватьИсключение = Ложь)
	Возврат "";
КонецФункции
""" + "".join(
    DISPATCH.format(name) for name in ("ПередВыгрузкой", "ПослеВыгрузки", "ПослеЗагрузки")
)
SELECTORS = """
Функция ИспользоватьОбработчики{0}ИзМодуляОбработки(ИмяПланаОбмена) Экспорт

	Возврат {1};

КонецФункции
"""
REGISTER = SELECTORS.format("Выгрузки", "Истина") + SELECTORS.format("Загрузки", "Истина")


def branch(name: str, source: str) -> str:
    return (
        f"\tЕсли Отладка Тогда\n\t\tВыполнитьОбработчик_{name}(ПКО);\n"
        f"\tИначе\n\t\tВыполнить({source});\n\tКонецЕсли;\n"
    )


EXPORT = (
    '&Вместо("Выгрузить")\nПроцедура Т_Выгрузить(Знач Объект, ПКО, Режим = "а,б)")\n'
    + branch("ПередВыгрузкой", "ПКО.ПередВыгрузкой")
    + branch("ПослеВыгрузки", "ПКО.ПослеВыгрузки")
    + "КонецПроцедуры\n"
)
IMPORT = (
    '&Вместо("Загрузить")\nФункция Т_Загрузить(ПКО)\n'
    + branch("ПослеЗагрузки", "Правило.ПослеЗагрузки")
    + "КонецФункции\n"
)
INITIALIZE = (
    '&Вместо("ИнициализироватьОбработки")\nФункция Т_Инициализировать(Иначе_ = Истина)\n'
    '\tВозврат "";\nКонецФункции\n'
)
OLD_INITIALIZE = INITIALIZE.replace("Иначе_ = Истина", "")


def selector(side: str, value: str = "Ложь") -> str:
    name = f"ИспользоватьОбработчики{side}ИзМодуляОбработки"
    return f'&Вместо("{name}")\nФункция Т_{side}(План)\n\tВозврат {value}; // выбор\nКонецФункции\n'


OFF = selector("Выгрузки") + selector("Загрузки")


def dump(
    root: Path, executor: str | None, register: str | None = None, name: str | None = None
) -> Path:
    """Модули выгрузки или расширения; `name` — имя расширения в его описании."""
    for path, text in ((EXECUTOR_MODULE, executor), (REGISTER_MODULE, register)):
        if text is not None:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text(text, "utf-8-sig")
    if name is not None:
        root.mkdir(parents=True, exist_ok=True)
        (root / "Configuration.xml").write_text(
            '<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses"><Configuration><Properties>'
            f"<Name>{name}</Name><ConfigurationExtensionPurpose>Customization"
            "</ConfigurationExtensionPurpose></Properties><ChildObjects/></Configuration>"
            "</MetaDataObject>",
            "utf-8",
        )
    return root


@pytest.fixture
def base(tmp_path: Path) -> Path:
    root = tmp_path / "base"
    # Способ конфигурации определяет вызов по имени обработчика (`_CALL_BY_NAME`).
    call = "ВыполнитьМетодОбъекта(ОбработкаВыгрузки, ПКО.ИмяОбработчикаПередВыгрузкой)"
    assert call.rstrip(")") in BASE
    return dump(root, BASE, REGISTER)


def read(base: Path, *extensions: Path) -> HandlerModules:
    return read_handler_modules([base, *extensions])


def test_full_extension_returns_text(base: Path, tmp_path: Path) -> None:
    assert read(base).mode == MODULE
    result = read(base, dump(tmp_path / "e", EXPORT + IMPORT + INITIALIZE, OFF, HOOK_NAME))
    assert (result.mode, result.text_extension) == (TEXT, HOOK_NAME)
    assert result.reason == "" and result.problems == [] and result.processors == {}


def test_name_and_letter_case_do_not_matter(base: Path, tmp_path: Path) -> None:
    code = (EXPORT + IMPORT).replace("Выполнить(", "ВЫПОЛНИТЬ (").replace("&Вместо", "&ВМЕСТО")
    result = read(base, dump(tmp_path / "другое", code, OFF))
    assert (result.mode, result.text_extension) == (TEXT, "другое")


@pytest.mark.parametrize(
    ("executor", "register", "reason"),
    [
        (EXPORT, OFF, "нет «Загрузить»"),
        (IMPORT, OFF, "нет «Выгрузить»"),
        # Из двух вызовов метода текст исполняет только один.
        (EXPORT.replace("Выполнить(ПКО.ПослеВыгрузки);", "") + IMPORT, OFF, "нет «Выгрузить»"),
        # `Выполнить` в комментарии и метод объекта `Запрос.Выполнить()` кодом правил не считаются.
        (EXPORT + IMPORT.replace("Выполнить(П", "// Выполнить(П"), OFF, "нет «Загрузить»"),
        (EXPORT + IMPORT.replace("Выполнить(П", "Запрос.Выполнить(П"), OFF, "нет «Загрузить»"),
        (EXPORT + IMPORT, selector("Выгрузки"), "не отключён для загрузки"),
        (EXPORT + IMPORT, None, "не отключён для выгрузки и загрузки"),
        (
            EXPORT + IMPORT,
            selector("Выгрузки") + selector("Загрузки", 'ИмяПланаОбмена <> "А"'),
            "не отключён для загрузки",
        ),
        ("", OFF, "ИспользоватьОбработчикиВыгрузкиИзМодуляОбработки"),
        (INITIALIZE, None, "заменяет «ИнициализироватьОбработки»"),
    ],
)
def test_partial_extension_is_unknown_with_reason(
    base: Path, tmp_path: Path, executor: str, register: str | None, reason: str
) -> None:
    result = read(base, dump(tmp_path / "e", executor, register, HOOK_NAME))
    assert result.mode == UNKNOWN and reason in result.reason
    assert result.text_extension == ""


def test_new_method_of_executor_is_named(base: Path, tmp_path: Path) -> None:
    extension = dump(tmp_path / "e", EXPORT + IMPORT, OFF, HOOK_NAME)
    added = "Процедура Очистить(ПОД)\n\tВыполнитьОбработчик_ПослеОчистки(ПОД);\nКонецПроцедуры\n"
    dump(base, BASE + added)
    result = read(base, extension)
    assert result.mode == UNKNOWN and "нет «Очистить»" in result.reason


def test_mismatched_helper_is_reported_and_rest_works(base: Path, tmp_path: Path) -> None:
    code = EXPORT + IMPORT + OLD_INITIALIZE
    result = read(base, dump(tmp_path / "e", code, OFF, HOOK_NAME))
    assert (result.mode, result.text_extension) == (TEXT, HOOK_NAME)
    (problem,) = result.problems
    assert (problem.extension, problem.method) == (HOOK_NAME, "ИнициализироватьОбработки")
    assert problem.found == "Функция Т_Инициализировать()"
    assert problem.expected == "Функция ИнициализироватьОбработки(ВызыватьИсключение = Ложь)"
    assert code.splitlines()[problem.line - 1] == problem.found
    # Одна неподходящая замена, меняющая только выбор обработки, способ не портит.
    alone = read(base, dump(tmp_path / "alone", OLD_INITIALIZE, None, HOOK_NAME))
    assert alone.mode == MODULE and len(alone.problems) == 1


@pytest.mark.parametrize(
    "header",
    [
        "Функция Т_Загрузить()",
        "Функция Т_Загрузить(ПКО, Ещё = Ложь)",
        "Функция Т_Загрузить(Знач ПКО)",
        "Процедура Т_Загрузить(ПКО)",
    ],
)
def test_mismatched_handler_method_is_uncovered(base: Path, tmp_path: Path, header: str) -> None:
    code = EXPORT + IMPORT.replace("Функция Т_Загрузить(ПКО)", header)
    if header.startswith("Процедура"):
        code = code.replace("КонецФункции", "КонецПроцедуры")
    result = read(base, dump(tmp_path / "e", code, OFF, HOOK_NAME))
    assert result.mode == UNKNOWN and "нет «Загрузить»" in result.reason
    assert [item.method for item in result.problems] == ["Загрузить"]


def test_names_and_defaults_do_not_matter(base: Path, tmp_path: Path) -> None:
    code = EXPORT.replace('Знач Объект, ПКО, Режим = "а,б)"', "ЗНАЧ А, Б, В") + IMPORT
    result = read(base, dump(tmp_path / "e", code, OFF, HOOK_NAME))
    assert result.mode == TEXT and result.problems == []


def test_before_and_after_are_checked_other_modules_are_not(base: Path, tmp_path: Path) -> None:
    hooks = (
        '&Перед("Загрузить")\nПроцедура Т_До()\nКонецПроцедуры\n'
        '&После("Выгрузить")\nПроцедура Т_После(Знач А, Б, В)\nКонецПроцедуры\n'
        '&После("НетТакого")\nПроцедура Т_Нет(А)\nКонецПроцедуры\n'
    )
    extension = dump(tmp_path / "e", hooks, None, HOOK_NAME)
    other = Path("CommonModules", "Прочее", "Ext", "Module.bsl")
    for root, text in ((base, "Процедура Б(А) Экспорт\nКонецПроцедуры\n"), (extension, "")):
        (root / other).parent.mkdir(parents=True)
        (root / other).write_text(text or '&После("Б")\nПроцедура Т_Б()\nКонецПроцедуры\n', "utf-8")
    result = read(base, extension)
    assert result.mode == MODULE
    assert [item.method for item in result.problems] == ["Загрузить"]


def test_later_extension_changes_the_answer(base: Path, tmp_path: Path) -> None:
    text = dump(tmp_path / "t", EXPORT + IMPORT, OFF, HOOK_NAME)
    proceed = dump(
        tmp_path / "p",
        '&Вместо("Загрузить")\nФункция П(ПКО)\n\tВозврат ПродолжитьВызов(ПКО);\nКонецФункции\n',
    )
    assert read(base, text, proceed).mode == TEXT
    back = dump(
        tmp_path / "b",
        '&Вместо("Загрузить")\nФункция П(ПКО)\n\tВыполнитьОбработчик_ПослеЗагрузки(ПКО);\n'
        "КонецФункции\n",
    )
    result = read(base, text, back)
    assert result.mode == UNKNOWN and "нет «Загрузить»" in result.reason
    assert read(base, back).mode == MODULE


def test_old_library_stays_text(base: Path, tmp_path: Path) -> None:
    """Прежняя БСП исполняет текст и сама: расширение ничего не меняет, но и не портит ответ."""
    dump(base, BASE + "Процедура Старая()\n\tВыполнить(ПКО.ПередВыгрузкой);\nКонецПроцедуры\n")
    full = dump(tmp_path / "e", EXPORT + IMPORT + INITIALIZE, OFF, HOOK_NAME)
    for extensions in ([], [full]):
        result = read(base, *extensions)
        assert (result.mode, result.text_extension, result.reason) == (TEXT, "", "")
    partial = dump(tmp_path / "p", EXPORT + INITIALIZE, OFF, HOOK_NAME)
    assert read(base, partial).mode == UNKNOWN


def test_meta_round_trip_keeps_new_fields(base: Path, tmp_path: Path) -> None:
    extension = dump(tmp_path / "e", EXPORT + IMPORT + OLD_INITIALIZE, OFF, HOOK_NAME)
    value = read(base, extension)
    assert HandlerModules.load({"kd2_handlers": value.dump()}) == value
    old = '{"mode": "module", "processors": {}}'
    assert HandlerModules.load({"kd2_handlers": old}) == HandlerModules(MODULE)


def service_with(make: Make, tmp_path: Path, executor: str, register: str | None = OFF):
    """Сервис со структурами «base» и «both» — без расширения и с ним."""
    result = make(BASE)
    dump(result.root, None, REGISTER)
    extension = dump(tmp_path / "text-ext", executor, register, HOOK_NAME)
    load = result.service.structure_load_xml
    return result, lambda force=False: load("both", str(result.root), [str(extension)], force)


def test_load_answer_names_mode_and_problems(stand: Make, tmp_path: Path) -> None:
    base, load = service_with(stand, tmp_path, EXPORT + IMPORT + OLD_INITIALIZE)
    plain = base.service.structure_load_xml("base", str(base.root), [], True)
    assert plain["kd2_handlers"] == {"mode": MODULE}
    first, second = load(), load()
    assert (first["reused"], second["reused"]) == (False, True)
    assert first["kd2_handlers"] == second["kd2_handlers"]
    view = first["kd2_handlers"]
    assert (view["mode"], view["extension"], view["problems_total"]) == (TEXT, HOOK_NAME, 1)
    assert "ИнициализироватьОбработки" in view["problems"][0]
    assert "безопасный режим" in view["note"]


def test_load_answer_without_executor_has_no_field(tmp_path: Path, stand: Make) -> None:
    base = stand(BASE)
    (base.root / EXECUTOR_MODULE).unlink()
    assert "kd2_handlers" not in base.service.structure_load_xml("no", str(base.root), [], True)


def issues(report: dict) -> list[str]:
    return [item["check"] for item in report["issues"]["items"]]


def test_validation_with_text_extension(stand: Make, tmp_path: Path) -> None:
    base, load = service_with(stand, tmp_path, EXPORT + IMPORT + OLD_INITIALIZE)
    load()
    pvd = (
        "<Правило><Код>В</Код><СпособОтбораДанных>СтандартнаяВыборка</СпособОтбораДанных>"
        "<ПередОбработкойПравила>А = Правило;</ПередОбработкойПравила></Правило>"
    )
    project = base.open("ExchangeRules", rules_xml(BODY, pvd=pvd))
    validate = base.service.rules_validate
    before = issues(validate(project, "base", None, None, "handlers.", 0, 50))
    assert "handlers.module_missing" in before and PVD_RULE_VARIABLE not in before
    after = validate(project, "both", None, None, "handlers.", 0, 50)
    assert issues(after).count("handlers.extension_method") == 1
    assert not [name for name in issues(after) if name.startswith("handlers.module")]
    assert PVD_RULE_VARIABLE in issues(after)
    with pytest.raises(Kd2Error, match=HOOK_NAME):
        base.service.handlers_extension_build(project, "both", "kit")


def test_side_without_handlers_gets_no_warning(stand: Make, tmp_path: Path) -> None:
    base, load = service_with(stand, tmp_path, EXPORT + IMPORT + OLD_INITIALIZE)
    load()
    project = base.open("Empty", rules_xml())
    report = base.service.rules_validate(project, "both", None, None, "handlers.", 0, 50)
    assert issues(report) == []


def test_unknown_mode_reason_reaches_validation_and_builder(stand: Make, tmp_path: Path) -> None:
    base, load = service_with(stand, tmp_path, EXPORT)
    load()
    project = base.open("ExchangeRules", rules_xml(BODY))
    report = base.service.rules_validate(project, "both", None, None, "handlers.", 0, 50)
    assert "нет «Загрузить»" in str(report["skipped"])
    with pytest.raises(Kd2Error, match="нет «Загрузить»"):
        base.service.handlers_extension_build(project, "both", "kit")


def test_with_extension_of_handlers_kit_in_any_order(stand: Make, tmp_path: Path) -> None:
    base, _load = service_with(stand, tmp_path, EXPORT + IMPORT)
    # Типовая обработка есть — комплект подставляет свою перехватом.
    folder = base.root / "DataProcessors" / "Обмен_Выгрузка"
    (folder / "Ext").mkdir(parents=True)
    folder.with_suffix(".xml").write_text("<MetaDataObject/>", "utf-8")
    text = procedure("ПКО_Товары_ПередВыгрузкойОбъекта", "Отказ = Ложь;")
    (folder / "Ext" / "ObjectModule.bsl").write_text(text, "utf-8-sig")
    base.service.structure_load_xml("base", str(base.root), [], True)
    base.build(base.open("ExchangeRules", rules_xml(BODY)))
    kit, extension = base.kit / "extension", tmp_path / "text-ext"
    assert read(base.root, kit).mode == MODULE
    for order in ((kit, extension), (extension, kit)):
        result = read(base.root, *order)
        assert (result.mode, result.text_extension) == (TEXT, HOOK_NAME)
