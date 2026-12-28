"""Формы кода, на которых чтение способа исполнения ошибалось молча (ревью 28.12.2026, находки 1–8).

У каждой формы есть пара: вход с нарушением и чистый пример. Ожидаемое записано явно.
"""

from pathlib import Path

import pytest

from kd_rules_mcp.structures.handler_modules import MODULE, TEXT, UNKNOWN, read_routines
from kd_rules_mcp.validation.handler_modules import MODULE_PROCEDURE, MODULE_TEXT
from tests.test_handler_modules import (
    NEW,
    Build,
    build,
    check,
    found,
    procedure,
    rules_xml,
    skipped,
)
from tests.test_text_handlers_extension import (
    BASE,
    EXPORT,
    HOOK_NAME,
    IMPORT,
    INITIALIZE,
    OFF,
    OLD_INITIALIZE,
    REGISTER,
    base,
    dump,
    read,
    selector,
)

__all__ = ["base", "build"]

PROCEED = "ПродолжитьВызов(ПКО);"
SELECT = "ИспользоватьОбработчикиВыгрузкиИзМодуляОбработки"


def load(body: str, header: str = "Функция П(ПКО)") -> str:
    """Замена метода «Загрузить» с заданным телом."""
    return f'&Вместо("Загрузить")\n{header}\n{body}\nКонецФункции\n'


def passing(body: str) -> str:
    """Замена функции выбора для выгрузки."""
    return f'&Вместо("{SELECT}")\nФункция П(План)\n{body}\nКонецФункции\n'


@pytest.fixture
def text(tmp_path: Path) -> Path:
    """Полное расширение, с которым база исполняет текст правил."""
    return dump(tmp_path / "text", EXPORT + IMPORT + INITIALIZE, OFF, HOOK_NAME)


# --- Находка 1: условная передача вызова ---------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        f"Если ЗначениеЗаполнено(ПКО) Тогда\n\tВозврат 0;\nКонецЕсли;\nВозврат {PROCEED}",
        f"Если ЗначениеЗаполнено(ПКО) Тогда\n\t{PROCEED}\nКонецЕсли;",
        f"Для Каждого Стр Из ПКО Цикл\n\t{PROCEED}\nКонецЦикла;",
        f"Попытка\n\tПроверить(ПКО);\n\t{PROCEED}\nИсключение\nКонецПопытки;",
        f"Перейти ~Конец;\n{PROCEED}\n~Конец:",
        f"~Снова: {PROCEED}\nЕсли ПКО = 1 Тогда\n\tПерейти ~Снова;\nКонецЕсли;",
        f"Пока ПКО = 1 Цикл\n\tА = 1;\n\t{PROCEED}\nКонецЦикла;",
        f'ВызватьИсключение "Стоп";\n{PROCEED}',
        f"Если ПКО = 1 Тогда\n\tВызватьИсключение 1;\nКонецЕсли;\n{PROCEED}",
        "Возврат ПродолжитьВызов(ПКО) + 1;",
        "Возврат Число(ПродолжитьВызов(ПКО));",
        "Возврат ?(ПКО = 1, ПродолжитьВызов(ПКО), 0);",
        "А = ПКО = 1 И ПродолжитьВызов(ПКО);",
        f"{PROCEED}\n{PROCEED}",
        f"ВыполнитьОбработчик_ПослеЗагрузки(ПКО);\n{PROCEED}",
        f"Выполнить(ПКО.ПослеЗагрузки);\n{PROCEED}",
    ],
)
def test_conditional_proceed_is_unknown(base: Path, text: Path, tmp_path: Path, body: str) -> None:
    wrapper = dump(tmp_path / "w", load(body), None, "Обёртка")
    for extensions in ([wrapper], [text, wrapper]):
        result = read(base, *extensions)
        assert result.mode == UNKNOWN
        assert "«Загрузить»" in result.reason and "«Обёртка»" in result.reason
    # Полная замена, наложенная позже, условную передачу перекрывает.
    assert read(base, wrapper, text).mode == TEXT


@pytest.mark.parametrize(
    "body",
    [
        f"Возврат {PROCEED}",
        PROCEED,
        f"// Если бы\nР = {PROCEED}\nВозврат Р;",
        f"Если ПКО = 1 Тогда\n\tСообщить(1);\nКонецЕсли;\n{PROCEED}",
        f"{PROCEED}\nЕсли ПКО = 1 Тогда\n\tВозврат 0;\nКонецЕсли;",
        f"~М: Возврат {PROCEED}",
        f"А . Б.В = {PROCEED}",
        "Возврат ПродолжитьВызов((ПКО))",
    ],
)
def test_unconditional_proceed_keeps_mode(
    base: Path, text: Path, tmp_path: Path, body: str
) -> None:
    wrapper = dump(tmp_path / "w", load(body))
    assert (read(base, wrapper).mode, read(base, wrapper).reason) == (MODULE, "")
    assert read(base, text, wrapper).mode == read(base, wrapper, text).mode == TEXT


@pytest.mark.parametrize(
    "body", ["Возврат ПродолжитьВызов(План);", "А = ПродолжитьВызов(План);\nВозврат А;"]
)
def test_selector_that_passes_the_call_changes_nothing(
    base: Path, text: Path, tmp_path: Path, body: str
) -> None:
    wrapper = dump(tmp_path / "w", None, passing(body))
    assert (read(base, wrapper).mode, read(base, wrapper).reason) == (MODULE, "")
    assert read(base, text, wrapper).mode == read(base, wrapper, text).mode == TEXT


@pytest.mark.parametrize(
    "body",
    [
        "Возврат Не ПродолжитьВызов(План);",
        "Возврат ПродолжитьВызов(Другой);",
        "А = ПродолжитьВызов(План);\nВозврат Б;",
        'Если План = "А" Тогда\n\tВозврат Ложь;\nКонецЕсли;\nВозврат ПродолжитьВызов(План);',
    ],
)
def test_selector_with_own_condition_is_unknown(
    base: Path, text: Path, tmp_path: Path, body: str
) -> None:
    wrapper = dump(tmp_path / "w", None, passing(body), "Обёртка")
    for extensions in ([wrapper], [text, wrapper]):
        result = read(base, *extensions)
        assert result.mode == UNKNOWN
        assert f"«{SELECT}»" in result.reason and "«Обёртка»" in result.reason
    assert read(base, wrapper, text).mode == TEXT


@pytest.mark.parametrize(
    ("body", "mode"),
    [
        ("ПродолжитьВызов(П);", MODULE),
        ("Если П = 1 Тогда\n\tПродолжитьВызов(П);\nКонецЕсли;", UNKNOWN),
        ("Сообщить(П);", UNKNOWN),
    ],
)
def test_replaced_dispatcher(base: Path, tmp_path: Path, body: str, mode: str) -> None:
    code = f'&Вместо("ВыполнитьОбработчик_ПослеЗагрузки")\nПроцедура Х(П)\n{body}\nКонецПроцедуры\n'
    result = read(base, dump(tmp_path / "w", code))
    assert result.mode == mode
    assert ("ВыполнитьОбработчик_ПослеЗагрузки" in result.reason) == (mode == UNKNOWN)


# --- Находка 2: ветки препроцессора --------------------------------------------------------------

EXIT, RUN = "Возврат 0;", "Выполнить(ПКО.ПослеЗагрузки);"


def fork(condition: str, first: str, second: str) -> str:
    return f"#Если {condition} Тогда\n{first}\n#Иначе\n{second}\n#КонецЕсли\n"


@pytest.mark.parametrize(
    ("condition", "mode"),
    [
        ("Сервер", UNKNOWN),
        ("Сервер Или ТолстыйКлиентОбычноеПриложение Или ВнешнееСоединение", UNKNOWN),
        ("Не Клиент И Сервер", UNKNOWN),
        ("Клиент", TEXT),
        ("Не Сервер", TEXT),
        ("ТонкийКлиент Или ВебКлиент", TEXT),
        ("ВнешнееСоединение", TEXT),
        ("МобильноеПриложениеСервер Или МобильныйАвтономныйСервер", TEXT),
        ("Не МобильныйАвтономныйСервер", UNKNOWN),
        ("Not MobileStandaloneServer", UNKNOWN),
    ],
)
def test_server_branch_is_read(
    base: Path, text: Path, tmp_path: Path, condition: str, mode: str
) -> None:
    """Ветка выбирается и внутри метода, и вокруг двух его объявлений."""
    inside = load(fork(condition, EXIT, RUN))
    around = fork(condition, load(EXIT), load(RUN))
    for name, code in (("i", inside), ("a", around)):
        result = read(base, text, dump(tmp_path / name, code))
        assert result.mode == mode
        assert ("«Загрузить»" in result.reason) == (mode == UNKNOWN)


@pytest.mark.parametrize("condition", ["Windows", "(Сервер)", "Сервер И Windows", "НовоеИмя"])
def test_unclear_branch_is_unknown_with_method(
    base: Path, text: Path, tmp_path: Path, condition: str
) -> None:
    for name, code in (
        ("i", load(fork(condition, EXIT, RUN))),
        ("a", fork(condition, load(EXIT), load(RUN))),
    ):
        result = read(base, text, dump(tmp_path / name, code))
        assert result.mode == UNKNOWN
        assert "«Загрузить»" in result.reason and "препроцессор" in result.reason
    # Та же ветка в методе, от которого способ не зависит, ответ не меняет.
    other = f"Процедура Своя()\n{fork(condition, EXIT, RUN)}КонецПроцедуры\n"
    assert read(base, text, dump(tmp_path / "o", other)).mode == TEXT
    # Известная часть условия решает его целиком.
    known = load(fork("Клиент И Windows", EXIT, RUN))
    assert read(base, text, dump(tmp_path / "k", known)).mode == TEXT


def test_unclear_branch_of_configuration_is_unknown(base: Path, text: Path) -> None:
    dump(base, BASE.replace("Функция Загрузить(ПКО)", "Функция Загрузить(ПКО)\n#Если Linux Тогда"))
    assert read(base).mode == UNKNOWN  # незакрытое условие
    code = BASE.replace(
        "\tВыполнитьОбработчик_ПослеЗагрузки(ПКО);\n",
        fork("Linux", "\tВыполнитьОбработчик_ПослеЗагрузки(ПКО);", "\tВозврат 0;"),
    )
    dump(base, code)
    result = read(base)
    assert result.mode == UNKNOWN and "«Загрузить»" in result.reason
    assert read(base, text).mode == TEXT  # тело заменено целиком
    header = "Функция Загрузить(ПКО)"
    dump(base, BASE.replace(header, fork("Linux", header, "Функция Загрузить(ПКО, Ещё)")))
    for extensions in ([], [text]):
        result = read(base, *extensions)
        assert result.mode == UNKNOWN and "«Загрузить»" in result.reason


def test_signature_of_server_branch_is_compared(base: Path, tmp_path: Path) -> None:
    two = "Функция Загрузить(ПКО, Ещё)\n\tВыполнитьОбработчик_ПослеЗагрузки(ПКО);\nКонецФункции"
    one = two.replace(", Ещё", "")
    clean = "Функция Загрузить(ПКО)\n\tВыполнитьОбработчик_ПослеЗагрузки(ПКО);\nКонецФункции"
    assert clean == one and clean in BASE
    extension = dump(tmp_path / "e", EXPORT + IMPORT, OFF, HOOK_NAME)

    dump(base, BASE.replace(clean, fork("Сервер", two, one)))
    result = read(base, extension)
    assert (result.mode, [item.method for item in result.problems]) == (UNKNOWN, ["Загрузить"])
    assert result.problems[0].expected == "Функция Загрузить(ПКО, Ещё)"

    dump(base, BASE.replace(clean, fork("Сервер", one, two)))
    result = read(base, extension)
    assert (result.mode, result.problems) == (TEXT, [])


def test_mismatch_in_inactive_branch_is_not_reported(base: Path, tmp_path: Path) -> None:
    code = EXPORT + IMPORT + fork("Клиент", OLD_INITIALIZE, INITIALIZE)
    result = read(base, dump(tmp_path / "e", code, OFF, HOOK_NAME))
    assert (result.mode, result.problems) == (TEXT, [])
    code = EXPORT + IMPORT + fork("Сервер", OLD_INITIALIZE, INITIALIZE)
    result = read(base, dump(tmp_path / "f", code, OFF, HOOK_NAME))
    assert (result.mode, len(result.problems)) == (TEXT, 1)


@pytest.mark.parametrize(("condition", "mode"), [("Клиент", MODULE), ("Сервер", TEXT)])
def test_old_execution_in_branch(base: Path, condition: str, mode: str) -> None:
    old = "Процедура Старая(ПКО)\n\tВыполнить(ПКО.ПередВыгрузкой);\nКонецПроцедуры"
    dump(base, BASE + fork(condition, old, ""))
    assert read(base).mode == mode
    dump(base, BASE + fork("Windows", old, ""))
    result = read(base)
    assert result.mode == UNKNOWN and "препроцессор" in result.reason


HELPER = "Функция Помощник(ПКО)\n\tВозврат 1;\nКонецФункции\n"


@pytest.mark.parametrize("swap", [False, True])
@pytest.mark.parametrize("shared", ["аннотация", "заголовок"])
def test_every_annotation_of_unclear_branch_counts(
    base: Path, text: Path, tmp_path: Path, swap: bool, shared: str
) -> None:
    """Аннотации в разных ветках, тело общее: возможна любая, порядок веток неважен."""
    dump(base, BASE + HELPER)
    hooks = ['&Вместо("Загрузить")', '&Вместо("Помощник")']
    head = "Функция П(ПКО)"

    def code(condition: str) -> str:
        first, second = hooks[::-1] if swap else hooks
        if shared == "заголовок":
            return (
                fork(condition, f"{first}\n{head}", f"{second}\n{head}")
                + "\tВозврат 0;\nКонецФункции\n"
            )
        return fork(condition, first, second) + f"{head}\n\tВозврат 0;\nКонецФункции\n"

    unclear = dump(tmp_path / "u", code("Windows"), None, "Обёртка")
    for extensions in ([unclear], [text, unclear]):
        result = read(base, *extensions)
        assert result.mode == UNKNOWN
        assert "«Загрузить»" in result.reason and "«Обёртка»" in result.reason
    # Ветка известна — действует одна аннотация.
    replaces_load = dump(tmp_path / "s", code("Клиент" if swap else "Сервер"))
    assert read(base, text, replaces_load).mode == UNKNOWN
    replaces_helper = dump(tmp_path / "c", code("Сервер" if swap else "Клиент"))
    assert read(base, text, replaces_helper).mode == TEXT


@pytest.mark.parametrize(
    "header",
    [
        '&Вместо("Помощник")\nФункция П(А, Б, В)',
        '&Перед("Выгрузить")\nПроцедура П(А, Б, В)',
        '&После("Выгрузить")\nПроцедура П(А, Б, В)',
        '&Вместо("Загрузить")\nФункция П(А, Б, В)',
    ],
)
@pytest.mark.parametrize("condition", ["", "Windows", "Сервер"])
def test_mismatch_is_reported_whatever_the_body(
    base: Path, text: Path, tmp_path: Path, header: str, condition: str
) -> None:
    """Условие внутри тела на заголовок не влияет: метод не подходит, прежняя замена остаётся."""
    dump(base, BASE + HELPER)
    body = fork(condition, "\tСообщить(1);", "") if condition else ""
    end = "КонецФункции" if "Функция" in header else "КонецПроцедуры"
    result = read(base, text, dump(tmp_path / "w", f"{header}\n{body}{end}\n"))
    assert (result.mode, len(result.problems)) == (TEXT, 1)
    # Функцию платформа даёт только заменить, поэтому `&Перед` и `&После` — на процедуре.
    replaced = "Вместо" in header
    right = header.replace("А, Б, В", "ПКО" if replaced else 'Знач А, Б, В = "а,б)"')
    code = f"{right}\n{body}{PROCEED if replaced else ''}\n{end}\n"
    result = read(base, text, dump(tmp_path / "r", code))
    assert (result.mode, result.problems) == (TEXT, [])


def test_unclear_header_neither_acts_nor_warns(base: Path, tmp_path: Path) -> None:
    """Под `#Если Windows` стоит сама аннотация: на замену нельзя ни рассчитывать, ни пенять."""
    hook = '&Вместо("Загрузить")\n'
    code = EXPORT + IMPORT.replace(hook, fork("Windows", hook.strip(), ""))
    result = read(base, dump(tmp_path / "u", code, OFF, HOOK_NAME))
    assert result.mode == UNKNOWN and "«Загрузить»" in result.reason
    dump(base, BASE + HELPER)
    wrong = fork("Windows", '&Вместо("Помощник")', "") + "Функция П(А, Б)\nКонецФункции\n"
    assert read(base, dump(tmp_path / "w", wrong)).problems == []


def test_unclear_line_that_decides_nothing(base: Path, text: Path, tmp_path: Path) -> None:
    message = fork("Windows", "\tСообщить(1);", "")
    full = (EXPORT + IMPORT).replace("\tЕсли Отладка", message + "\tЕсли Отладка")
    assert read(base, dump(tmp_path / "f", full, OFF, HOOK_NAME)).mode == TEXT
    leave = full.replace("Сообщить(1)", "Возврат")
    assert read(base, dump(tmp_path / "l", leave, OFF, HOOK_NAME)).mode == UNKNOWN
    # В конфигурации такая строка не важна, а неясный вызов полная замена перекрывает.
    dump(base, BASE.replace("Функция Загрузить(ПКО)\n", "Функция Загрузить(ПКО)\n" + message))
    assert read(base).mode == MODULE and read(base, text).mode == TEXT
    choice = "Функция ИспользоватьОбработчикиЗагрузкиИзМодуляОбработки(ИмяПланаОбмена) Экспорт\n"
    assert choice in REGISTER
    dump(base, BASE, REGISTER.replace(choice, choice + fork("Windows", "\tВозврат Ложь;", "")))
    assert read(base).mode == MODULE or "ЗагрузкиИзМодуля" in read(base).reason
    assert read(base, text).mode == TEXT


def test_unclear_place_of_old_execution_is_named(base: Path) -> None:
    run = fork("Windows", "\tВыполнить(ПКО.ПередВыгрузкой);", "")
    dump(base, BASE + f"Процедура Старая(ПКО)\n{run}КонецПроцедуры\n")
    result = read(base)
    assert result.mode == UNKNOWN and "«Старая»" in result.reason


# --- Находка 3: несколько директив перед методом -------------------------------------------------


@pytest.mark.parametrize("order", ["&НаСервере\n{0}\n", "{0}\n&НаСервере\n", "{0} &НаСервере\n"])
def test_hook_among_other_directives(base: Path, text: Path, tmp_path: Path, order: str) -> None:
    hook = '&Вместо("Загрузить")'
    code = load(EXIT).replace(hook + "\n", order.format(hook))
    result = read(base, text, dump(tmp_path / "x", code))
    assert result.mode == UNKNOWN and "«Загрузить»" in result.reason

    wrong = load(EXIT, "Функция П()").replace(hook + "\n", order.format(hook))
    result = read(base, text, dump(tmp_path / "w", wrong))
    assert (result.mode, [item.method for item in result.problems]) == (TEXT, ["Загрузить"])

    clean = EXPORT + IMPORT.replace(hook + "\n", order.format(hook))
    assert read(base, dump(tmp_path / "c", clean, OFF, HOOK_NAME)).mode == TEXT


# --- Находка 4: правка конца многострочной строки ------------------------------------------------


def test_edited_end_of_multiline_literal(base: Path, tmp_path: Path) -> None:
    edited = (
        '&ИзменениеИКонтроль("Прочее")\nПроцедура Т_Прочее()\n\tА = "ВЫБРАТЬ\n'
        '#Удаление\n\t|1";\n#КонецУдаления\n#Вставка\n\t|2";\n#КонецВставки\nКонецПроцедуры\n'
    )
    code = edited + EXPORT + IMPORT + OLD_INITIALIZE
    result = read(base, dump(tmp_path / "e", code, OFF, HOOK_NAME))
    assert (result.mode, [item.method for item in result.problems]) == (
        TEXT,
        ["ИнициализироватьОбработки"],
    )
    line = result.problems[0].line
    assert code.splitlines()[line - 1] == result.problems[0].found
    assert [item.name for item in read_routines(code)] == [
        "Т_Прочее",
        "Т_Выгрузить",
        "Т_Загрузить",
        "Т_Инициализировать",
    ]


def test_deletion_markers_in_comments_are_ignored(base: Path, tmp_path: Path) -> None:
    line = "\t\tВыполнить(Правило.ПослеЗагрузки);"
    assert line in IMPORT
    commented = IMPORT.replace(line, f"// #Удаление\n{line}\n// #КонецУдаления")
    result = read(base, dump(tmp_path / "c", EXPORT + commented, OFF, HOOK_NAME))
    assert result.mode == TEXT
    real = IMPORT.replace(line, f"#Удаление\n{line}\n#КонецУдаления").replace(
        "&Вместо", "&ИзменениеИКонтроль"
    )
    result = read(base, dump(tmp_path / "r", EXPORT + real, OFF, HOOK_NAME))
    assert result.mode == UNKNOWN and "«Загрузить»" in result.reason


# --- Находка 5: метод на одной строке ------------------------------------------------------------


@pytest.mark.parametrize("separator", [" ", "\n"])
def test_one_line_method_ends_where_it_ends(
    base: Path, text: Path, tmp_path: Path, separator: str
) -> None:
    neighbour = f"{separator}Процедура Своя(ПКО)\n\t{RUN}\nКонецПроцедуры\n"
    short = '&Вместо("Загрузить")\nФункция П(ПКО) Возврат 0; КонецФункции'
    result = read(base, text, dump(tmp_path / "s", short + neighbour))
    assert result.mode == UNKNOWN and "«Загрузить»" in result.reason
    clean = f'&Вместо("Загрузить")\nФункция П(ПКО) {RUN} Возврат 0; КонецФункции'
    assert read(base, text, dump(tmp_path / "c", clean + neighbour)).mode == TEXT
    last = '&Вместо("Загрузить")\nФункция П() Возврат 0; КонецФункции'
    result = read(base, text, dump(tmp_path / "l", last))
    assert (result.mode, len(result.problems)) == (TEXT, 1)


def test_words_in_literals_do_not_end_method() -> None:
    body = '\tБ = "КонецПроцедуры"; // КонецПроцедуры\n\tВ = 1;\n'
    code = f"Процедура А() Экспорт\n{body}КонецПроцедуры\n"
    (item,) = read_routines(code)
    assert (item.name, item.exported) == ("А", True) and "В = 1;" in item.body


# --- Находка 6: метод объекта вместо оператора ---------------------------------------------------


@pytest.mark.parametrize("dot", ["Запрос.", "Запрос.\n\t\t", "Запрос . "])
def test_method_of_object_is_not_text_execution(base: Path, tmp_path: Path, dot: str) -> None:
    code = EXPORT + IMPORT.replace("Выполнить(П", dot + "Выполнить(П")
    result = read(base, dump(tmp_path / "e", code, OFF, HOOK_NAME))
    assert result.mode == UNKNOWN and "«Загрузить»" in result.reason


# --- Находка 7: английские ключевые слова --------------------------------------------------------


def test_english_keywords(base: Path, tmp_path: Path) -> None:
    code = (EXPORT + IMPORT).replace("Выполнить(", "Execute(").replace("&Вместо", "&Around")
    register = OFF.replace("Возврат Ложь", "Return False")
    full = dump(tmp_path / "e", code, register, HOOK_NAME)
    assert read(base, full).mode == TEXT
    wrapper = dump(tmp_path / "w", load("Return ProceedWithCall(ПКО);"))
    assert read(base, wrapper).mode == MODULE and read(base, full, wrapper).mode == TEXT
    early = load("If ПКО = 1 Then\n\tReturn 0;\nEndIf;\nReturn ProceedWithCall(ПКО);")
    assert read(base, full, dump(tmp_path / "c", early)).mode == UNKNOWN
    branches = load(fork("Сервер", EXIT, RUN))
    for ru, en in (("#Если", "#If"), ("#Иначе", "#Else"), ("#КонецЕсли", "#EndIf")):
        branches = branches.replace(ru, en)
    branches = branches.replace("Сервер Тогда", "Server Then")
    assert read(base, full, dump(tmp_path / "b", branches)).mode == UNKNOWN
    header = load(EXIT, "Async Function П(ПКО, Ещё)")
    assert len(read(base, full, dump(tmp_path / "a", header)).problems) == 1


def test_english_execution_in_old_library(base: Path) -> None:
    dump(base, BASE + "Процедура Старая()\n\tExecute(ПКО.ПередВыгрузкой);\nКонецПроцедуры\n")
    assert read(base).mode == TEXT


# --- Находка 8: какое расширение действует -------------------------------------------------------


def test_acting_extension_is_named(base: Path, text: Path, tmp_path: Path) -> None:
    second = dump(tmp_path / "s", EXPORT + IMPORT, OFF, "Второе")
    assert read(base, text, second).text_extension == "Второе"
    assert read(base, second, text).text_extension == HOOK_NAME
    methods = dump(tmp_path / "m", EXPORT + IMPORT, None, "Методы")
    choice = dump(tmp_path / "c", None, OFF, "Выбор")
    assert read(base, methods, choice).text_extension == "Методы, Выбор"
    assert read(base, choice, methods).text_extension == "Выбор, Методы"


# --- Параметры простой передачи ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "passed", "mode"),
    [
        ("Знач План, Вид = 1", "План, Вид", MODULE),
        ("Знач План, Вид = 1", "ПЛАН , вид", MODULE),
        ("Знач План, Вид = 1", "Вид, План", UNKNOWN),
        ("Знач План, Вид = 1", "План", UNKNOWN),
        ("", "", MODULE),
        ("", "1", UNKNOWN),
    ],
)
def test_passed_arguments(base: Path, tmp_path: Path, params: str, passed: str, mode: str) -> None:
    dump(base, None, REGISTER.replace("(ИмяПланаОбмена)", f"({params})"))
    code = (
        f'&Вместо("{SELECT}")\nФункция П({params})\n'
        f"\tВозврат ПродолжитьВызов({passed});\nКонецФункции\n"
    )
    result = read(base, dump(tmp_path / "w", None, code))
    assert (result.mode, result.problems) == (mode, [])


# --- Оборванные модули ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ('&Вместо("Загрузить")\nФункция П(ПКО)\n\tВозврат 0;\n', "«П»"),
        ("#Если Клиент Тогда\n" + load("Возврат 0;"), "#Если"),
        ("#Удаление\n" + load("Возврат 0;"), "#Удаление"),
        (load("Возврат 0;") + "#КонецЕсли\n", "#КонецЕсли"),
        ("Функция А(ПКО)\n" + load(PROCEED), "«П»"),
    ],
)
def test_broken_module_is_unknown(
    base: Path, text: Path, tmp_path: Path, code: str, reason: str
) -> None:
    broken = dump(tmp_path / "b", code, None, "Обрыв")
    for extensions in ([broken], [text, broken], [broken, text]):
        result = read(base, *extensions)
        assert result.mode == UNKNOWN
        assert "прочитан не полностью" in result.reason
        assert "«Обрыв»" in result.reason and reason in result.reason
    dump(base, BASE + code)
    assert "конфигурации прочитан не полностью" in read(base).reason


# --- Процедуры обработок под условием ------------------------------------------------------------

EVENT = "ПКО_Товары_ПередВыгрузкойОбъекта"
SAME, OTHER = procedure(EVENT, "Отказ = Истина;"), procedure(EVENT, "Отказ = Ложь;")
XML = rules_xml("<ПередВыгрузкой>Отказ = Истина;</ПередВыгрузкой>")


@pytest.mark.parametrize(
    ("condition", "first", "second", "issues", "skips"),
    [
        ("Windows", OTHER, SAME, [], 1),
        ("Windows", SAME, OTHER, [], 1),
        ("Windows", SAME, "", [], 1),
        ("Не МобильныйАвтономныйСервер", OTHER, SAME, [MODULE_TEXT], 0),
        ("Не МобильныйАвтономныйСервер", SAME, OTHER, [], 0),
        ("Клиент", SAME, "", [MODULE_PROCEDURE], 0),
    ],
)
def test_processor_procedure_in_branch(
    build: Build, condition: str, first: str, second: str, issues: list[str], skips: int
) -> None:
    source = build(NEW, {"Обмен_Выгрузка": fork(condition, first, second)})
    report = check(XML, source, None)
    assert [name for name, _address in found(report)] == issues
    reasons = [item for item in skipped(report) if EVENT in item]
    assert len(reasons) == skips


def test_broken_processor_is_skipped(build: Build) -> None:
    other = "Процедура Б() Экспорт\nКонецПроцедуры\nПроцедура В() Экспорт\n"
    report = check(XML, build(NEW, {"Обмен_Выгрузка": other}), None)
    assert found(report) == [] and any(EVENT in item for item in skipped(report))
    report = check(XML, build(NEW, {"Обмен_Выгрузка": other + "КонецПроцедуры\n"}), None)
    assert [name for name, _address in found(report)] == [MODULE_PROCEDURE]


def test_branch_inside_handler_is_compared_as_written(build: Build) -> None:
    """Отпечаток берётся с исходного тела: ветка внутри обработчика — тоже его текст."""
    body = "#Если Клиент Тогда\nОтказ = Ложь;\n#КонецЕсли\nОтказ = Истина;"
    xml = rules_xml(f"<ПередВыгрузкой>{body}</ПередВыгрузкой>")
    same = build(NEW, {"Обмен_Выгрузка": procedure(EVENT, body)})
    assert found(check(xml, same, None)) == []
    changed = build(NEW, {"Обмен_Выгрузка": procedure(EVENT, body.replace("Ложь", "Истина"))})
    assert [name for name, _address in found(check(xml, changed, None))] == [MODULE_TEXT]


# --- Чего определить нельзя ----------------------------------------------------------------------


def test_missing_register_module_is_unknown(tmp_path: Path) -> None:
    """Без модуля регистра заголовки функций выбора сверить не с чем."""
    extension = dump(tmp_path / "e", EXPORT + IMPORT, OFF, HOOK_NAME)
    result = read(dump(tmp_path / "no", BASE), extension)
    assert result.mode == UNKNOWN and "ManagerModule.bsl" in result.reason
    assert read(dump(tmp_path / "yes", BASE, REGISTER), extension).mode == TEXT


def test_unrecognised_executor_has_reason(base: Path) -> None:
    dump(base, "Процедура Выгрузить(ПКО)\n\tСделать(ПКО);\nКонецПроцедуры\n")
    result = read(base)
    assert result.mode == UNKNOWN and "исполнител" in result.reason
    assert read(dump(base, BASE)).reason == ""


def test_selector_value_other_than_false_is_unknown(base: Path, tmp_path: Path) -> None:
    mixed = selector("Выгрузки") + selector("Загрузки", "Истина")
    result = read(base, dump(tmp_path / "e", EXPORT + IMPORT, mixed, HOOK_NAME))
    assert result.mode == UNKNOWN and "загрузки" in result.reason
