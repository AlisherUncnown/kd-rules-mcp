"""Как конфигурация исполняет код обработчиков правил КД 2: из текста правил или из своих обработок.

Исполнитель — модуль объекта `КонвертацияОбъектовИнформационныхБаз`. До БСП 3.1.12.323 включительно
он выполняет текст, прочитанный из правил (`Выполнить(ПКО.ПередВыгрузкой)`, БСП:577). В БСП
3.1.12.381 таких вызовов нет: по имени вызывается процедура обработки `<ПланОбмена>_Выгрузка`
или `<ПланОбмена>_Загрузка` (БСП381:14357–14400, выбор обработки — БСП381:13436–13473), а текст
обработчика из правил только включает вызов (БСП381:5742–5748). `БСП381:N` — строки того же
модуля в БСП 3.1.12.381.

Способ определяется по коду выгрузки, а не по номеру версии: конфигурации с одной и той же
версией БСП бывают доработаны, а граница между сборками 323 и 381 неизвестна.

Расширение может вернуть исполнение текста — так делает расширение фирмы «1С» для работы с макетами
правил. Признаки берутся из кода, а не из имени: выбор обработок отключён для обоих направлений
(`ПДО381:103, 109` — модуль менеджера регистра `ПравилаДляОбменаДанными` той же БСП), и каждый метод
исполнителя с вызовами `ВыполнитьОбработчик_*` заменён методом, который выполняет текст.

Читается код, который исполняет сервер: ветки `#Если` для клиента и внешнего соединения отброшены.
Условие ветки или передачи вызова, которое по тексту не решается, даёт «неизвестно» с причиной:
вычислителя кода здесь нет.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from lxml import etree

from kd_rules_mcp.kd2.bsl_preprocessor import apply_edits, broken_directive, server_text
from kd_rules_mcp.kd2.bsl_text import bsl_code, literals, previous_char, strip_comments

EXECUTOR = "КонвертацияОбъектовИнформационныхБаз"
RULES_REGISTER = "ПравилаДляОбменаДанными"
EXECUTOR_MODULE = Path("DataProcessors", EXECUTOR, "Ext", "ObjectModule.bsl")
REGISTER_MODULE = Path("InformationRegisters", RULES_REGISTER, "Ext", "ManagerModule.bsl")
EXPORT_SUFFIX = "_Выгрузка"
IMPORT_SUFFIX = "_Загрузка"
# Имя обработки исполнитель берёт из своих реквизитов (БСП381:13450–13471), заполняет их процедура
# общего модуля (ОбменДаннымиСервер:5059–5099 той же БСП): здесь её дополняет расширение
# `handlers_extension_build`.
EXPORT_ATTRIBUTE = "ОбработчикиВыгрузки"
IMPORT_ATTRIBUTE = "ОбработчикиЗагрузки"
MANAGER_MODULE = "ОбменДаннымиСервер"
MANAGER_METHOD = "УстановитьМенеджерОбработчиковКонвертации"
# Ключ meta структуры.
META_KEY = "kd2_handlers"

TEXT = "text"  # исполняется текст из правил
MODULE = "module"  # исполняются процедуры обработок конфигурации
UNKNOWN = "unknown"  # исполнитель есть, способ не опознан
ABSENT = "absent"  # исполнителя в конфигурации нет
ANY_PROCEDURE = "*"

_EXECUTE_TEXT = re.compile(
    r"\b(?:Выполнить|Execute)\s*\(\s*ПКО\s*\.\s*ПередВыгрузкой\s*\)", re.IGNORECASE
)
_CALL_BY_NAME = re.compile(
    r"\bВыполнитьМетодОбъекта\s*\(\s*ОбработкаВыгрузки\s*,\s*ПКО\s*\.\s*ИмяОбработчикаПередВыгрузкой\b",
    re.IGNORECASE,
)
_HANDLER_CALL = re.compile(r"\bВыполнитьОбработчик_\w+\s*\(", re.IGNORECASE)
_EXECUTE = re.compile(r"\b(?:Выполнить|Execute)\s*\(", re.IGNORECASE)
_PROCEED = re.compile(r"\b(?:ПродолжитьВызов|ProceedWithCall)\s*\(", re.IGNORECASE)
_RETURN = r"(?:Возврат|Return)"
_RETURN_FALSE = re.compile(rf"\s*{_RETURN}\s+(?:Ложь|False)\s*;?\s*", re.IGNORECASE)
# Функция только возвращает результат прежней: `Возврат ПродолжитьВызов(…)` или через переменную.
_RETURN_PROCEED = re.compile(
    rf"\s*(?:{_RETURN}\s+|(\w+)\s*=\s*)(?:ПродолжитьВызов|ProceedWithCall)\s*\(([^()]*)\)\s*"
    rf"(?(1);\s*{_RETURN}\s+\1\s*);?\s*",
    re.IGNORECASE,
)
# Начало оператора, целиком состоящего из вызова: сам вызов, `Возврат` или присваивание.
_STATEMENT = re.compile(
    rf"(?:^|;)\s*(~\s*\w+\s*:\s*)?(?:{_RETURN}\s+|\w+(?:\s*\.\s*\w+)*\s*=\s*)?$", re.IGNORECASE
)
_GOTO = re.compile(r"\b(?:Перейти|Goto)\b", re.IGNORECASE)
_BLOCK = re.compile(
    r"\b(?:Если|If|Для|For|Пока|While|Попытка|Try"
    r"|(КонецЕсли|EndIf|КонецЦикла|EndDo|КонецПопытки|EndTry))\b",
    re.IGNORECASE,
)
_LEAVE = re.compile(
    rf"\b(?:{_RETURN}|ВызватьИсключение|Raise|Перейти|Goto)\b",
    re.IGNORECASE,
)
_BY_VALUE = re.compile(r"\s*(?:Знач|Val)\s", re.IGNORECASE)
# Функции менеджера регистра, которыми БСП выбирает исполнение обработками.
_SELECTORS = {
    "использоватьобработчикивыгрузкиизмодуляобработки": "выгрузки",
    "использоватьобработчикизагрузкиизмодуляобработки": "загрузки",
}
_DISPATCH_PREFIX = "выполнитьобработчик_"
_INITIALIZE = "инициализироватьобработки"
_ROUTINE = re.compile(
    r"(?<![\w.])(?:(?:Асинх|Async)\s+)?(Процедура|Функция|Procedure|Function)\s+(\w+)\s*\(",
    re.IGNORECASE,
)
_ROUTINE_END = re.compile(
    r"(?<![\w.])(?:КонецПроцедуры|КонецФункции|EndProcedure|EndFunction)\b", re.IGNORECASE
)
_EXPORT = re.compile(r"\s*(?:Экспорт|Export)\b", re.IGNORECASE)
# Перед методом стоят и аннотация перехвата, и директивы компиляции — в любом порядке.
_DIRECTIVES = re.compile(r"(?:&\s*\w+\s*(?:\([^()]*\)\s*)?)+$")
_ANNOTATION = re.compile(r'&\s*(\w+)\s*\(\s*"(\w+)"\s*\)')
_REPLACING = frozenset({"вместо", "изменениеиконтроль", "around", "changeandvalidate"})
_HOOKING = _REPLACING | {"перед", "после", "before", "after"}
_FUNCTIONS = frozenset({"функция", "function"})
_HOOK = re.compile(
    rf"&\s*После\s*\(\s*\"{MANAGER_METHOD}\"\s*\)(.*?)^[ \t]*КонецПроцедуры",
    re.IGNORECASE | re.DOTALL | re.MULTILINE,
)
_HOOK_PLAN = re.compile(r"\bСтруктураНастроекОбмена\.ИмяПланаОбмена\s*<>\s*\"(\w+)\"\s*Тогда")
_HOOK_ATTRIBUTE = re.compile(
    rf"\bОбработкаОбменаДанными\.({EXPORT_ATTRIBUTE}|{IMPORT_ATTRIBUTE})\s*=\s*\"(\w+)\"\s*;"
)
_SPACES = re.compile(r"\s+")
_CONTINUATION = re.compile(r"\s*\n\s*\|")


@dataclass(frozen=True, slots=True)
class Routine:
    """Процедура модуля.

    `annotations` — аннотации перехвата перед методом: вид и метод расширяемого модуля. Их больше
    одной, только когда они стоят в разных ветках препроцессора.
    `body` — тело как написано, `code` — что из него исполняет сервер, без комментариев и содержимого
    литералов, `sure` — то же без веток, условие которых не вычисляется. `header_unclear` — под таким
    условием стоит аннотация или заголовок: неизвестно, действует ли метод вообще.
    """

    name: str
    body: str
    exported: bool
    annotations: tuple[tuple[str, str], ...] = ()
    params: tuple[str, ...] = ()
    is_function: bool = False
    line: int = 0
    code: str = ""
    sure: str = ""
    header_unclear: bool = False

    @property
    def hooks(self) -> str:
        """Метод расширяемого модуля, который перехватывает этот."""
        return self.annotations[-1][1] if self.annotations else ""

    @property
    def replaces(self) -> str:
        """Он же, если метод его заменяет, а не дополняет."""
        return self.hooks if self.annotations and self.annotations[-1][0] in _REPLACING else ""

    @property
    def signature(self) -> tuple[bool, tuple[bool, ...]]:
        """Что платформа сверяет у метода расширения: вид, число параметров и `Знач`.

        Имена и значения по умолчанию она не сверяет (проба на 8.3.27.2342: `design.md` изменения
        `text-handlers-extension`).
        """
        return self.is_function, tuple(_BY_VALUE.match(item) is not None for item in self.params)

    @property
    def param_names(self) -> list[str]:
        return [_BY_VALUE.sub("", item).partition("=")[0].strip() for item in self.params]

    @property
    def header(self) -> str:
        kind = "Функция" if self.is_function else "Процедура"
        return f"{kind} {self.name}({', '.join(self.params)})"


@dataclass(frozen=True, slots=True)
class HookProblem:
    """Метод расширения, который платформа не применит: заголовок не подходит к заменяемому."""

    extension: str
    module: str
    line: int
    method: str
    found: str
    expected: str

    @property
    def text(self) -> str:
        return (
            f"метод «{self.method}» расширение «{self.extension}» не перехватит: {self.module}, "
            f"строка {self.line} — «{self.found}», в конфигурации — «{self.expected}»"
        )


@dataclass(slots=True)
class HandlerModules:
    """Способ исполнения и отпечатки экспортных процедур обработок `<План>_Выгрузка/_Загрузка`.

    `processors` — имя обработки → имя процедуры (без учёта регистра) → отпечаток тела.
    `redirects` — имя типовой обработки (без учёта регистра) → имя обработки расширения, которую
    вместо неё подставляет перехват `handlers_extension_build`.
    `text_extension` — расширение, из-за которого исполняется текст правил; `reason` — почему способ
    не опознан; `problems` — методы расширений, которые платформа не применит.
    `unclear` — имя обработки → её процедуры, про которые неизвестно, какой код исполнится.
    `ANY_PROCEDURE` среди них — модуль прочитан не полностью, неизвестно про все.
    """

    mode: str = ABSENT
    processors: dict[str, dict[str, str]] = field(default_factory=dict)
    redirects: dict[str, str] = field(default_factory=dict)
    text_extension: str = ""
    reason: str = ""
    problems: list[HookProblem] = field(default_factory=list)
    unclear: dict[str, list[str]] = field(default_factory=dict)

    def is_unclear(self, processor: str, procedure: str) -> bool:
        names = self.unclear.get(processor.casefold(), ())
        return ANY_PROCEDURE in names or procedure.casefold() in names

    def processor(self, name: str) -> dict[str, str] | None:
        """Процедуры обработки; `None` — обработки в конфигурации нет."""
        return self.processors.get(name.casefold())

    def dump(self) -> str:
        """Значение для meta структуры."""
        return json.dumps(
            {
                "mode": self.mode,
                "processors": self.processors,
                "redirects": self.redirects,
                "text_extension": self.text_extension,
                "reason": self.reason,
                "problems": [asdict(item) for item in self.problems],
                "unclear": self.unclear,
            },
            ensure_ascii=False,
        )

    @staticmethod
    def load(meta: Mapping[str, str]) -> "HandlerModules | None":
        """Из meta структуры; `None` — способ не читался (MD83Exp или прежний кэш)."""
        raw = meta.get(META_KEY)
        if not raw:
            return None
        value = json.loads(raw)
        return HandlerModules(
            value["mode"],
            value["processors"],
            value.get("redirects", {}),
            value.get("text_extension", ""),
            value.get("reason", ""),
            [HookProblem(**item) for item in value.get("problems", [])],
            value.get("unclear", {}),
        )


def body_fingerprint(text: str) -> str:
    """Отпечаток кода без комментариев, пробелов и регистра; содержимое литералов — как есть.

    Перенос строки литерала сравнивается без отступа перед `|`: КД сдвигает тело обработчика на
    табуляцию, когда пишет его в процедуру (`ТелоПроцедурыСТабуляцией`,
    reference/kd2-cfg/DataProcessors/ВыгрузкаОбработчиков/Ext/ObjectModule.bsl:1250).
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    code = _SPACES.sub("", bsl_code(text)).casefold()
    values = [_CONTINUATION.sub("\n|", value) for value in literals(text)]
    digest = hashlib.sha256(json.dumps([code, values], ensure_ascii=False).encode())
    return digest.hexdigest()[:16]


def read_routines(text: str) -> list[Routine]:
    """Процедуры и функции модуля, которые можно вызвать по имени.

    `&Перед` и `&После` дополняют метод, а не дают своё имя: их здесь нет.
    """
    return [item for item in _routines(text)[0] if not item.hooks or item.replaces]


def _routines(text: str) -> tuple[list[Routine], str]:
    """Все методы модуля, включая `&Перед` и `&После`, и почему модуль прочитан не полностью.

    Заголовки в разных ветках препроцессора могут делить одно тело: у каждого свой `Routine`.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    directive = broken_directive(text)
    broken = f"директива {directive} без пары" if directive else ""
    text = apply_edits(text)
    active = server_text(text)
    code, sure = bsl_code(active.text), bsl_code(active.sure)
    kept = strip_comments(active.text)
    found: list[Routine] = []
    position = limit = 0
    while (head := _ROUTINE.search(code, position)) is not None:
        close = code.find(")", head.end())
        end = _ROUTINE_END.search(code, close) if close >= 0 else None
        line = text.count("\n", 0, head.start(1)) + 1
        if end is None:
            return found, broken or f"у метода «{head[2]}» (строка {line}) нет конца"
        # Значение параметра по умолчанию скобок не содержит: первая `)` закрывает список.
        export = _EXPORT.match(code, close + 1)
        start = export.end() if export else close + 1
        directives = _DIRECTIVES.search(kept[position : head.start()])
        first = position + directives.start() if directives is not None else head.start()
        unclear = active.is_unclear(first, start)
        if head.start() < limit and not unclear:
            broken = broken or f"метод «{head[2]}» (строка {line}) начат внутри другого"
        annotations = [
            (name.casefold(), method)
            for name, method in _ANNOTATION.findall(kept[first : head.start()])
            if name.casefold() in _HOOKING
        ]
        found.append(
            Routine(
                head[2],
                text[start : end.start()],
                export is not None,
                tuple(annotations),
                _params(code, kept, head.end(), close),
                head[1].casefold() in _FUNCTIONS,
                line,
                code[start : end.start()],
                sure[start : end.start()],
                unclear,
            )
        )
        # Следующий заголовок до конца этого метода — вторая ветка с общим телом.
        limit = end.end()
        shared = _ROUTINE.search(code, start, end.start()) is not None
        position = start if shared else limit
    return found, broken


def _params(code: str, kept: str, start: int, end: int) -> tuple[str, ...]:
    """Параметры, как написаны; запятая внутри литерала список не делит."""
    if not code[start:end].strip():
        return ()
    params: list[str] = []
    for part in code[start:end].split(","):
        params.append(_SPACES.sub(" ", kept[start : start + len(part)]).strip())
        start += len(part) + 1
    return tuple(params)


def _calls(pattern: re.Pattern[str], code: str) -> list[int]:
    """Позиции вызовов; метод объекта (`Запрос.Выполнить()`, в том числе с переносом) — не они."""
    found: list[int] = []
    for match in pattern.finditer(code):
        before = previous_char(code, match.start())
        if before is None or code[before] != ".":
            found.append(match.start())
    return found


def _proceeds(code: str) -> bool | None:
    """Передаёт ли метод вызов прежнему: `None` — нет, `True` — всегда и один раз.

    «Всегда» — вызов отдельным оператором вне `Если`, цикла и попытки, а выше нет выхода из метода.
    Остальное — `False`: условия не вычисляются.
    """
    calls = _calls(_PROCEED, code)
    if not calls:
        return None
    statement = _STATEMENT.search(code, 0, calls[0])
    if len(calls) > 1 or statement is None or not _ends_statement(code, calls[0]):
        return False
    if statement[1] and _GOTO.search(code):
        return False
    before = code[: statement.start()]
    blocks = [match[1] is None for match in _BLOCK.finditer(before)]
    return blocks.count(True) == blocks.count(False) and _LEAVE.search(before) is None


def _ends_statement(code: str, call: int) -> bool:
    """После закрывающей скобки вызова оператор кончается: результат ни в чём не участвует."""
    depth = 0
    for index in range(code.index("(", call), len(code)):
        depth += {"(": 1, ")": -1}.get(code[index], 0)
        if not depth:
            return code[index + 1 :].lstrip()[:1] in ("", ";")
    return False


def _returns_previous(item: Routine) -> bool:
    """Функция возвращает результат прежней с теми же параметрами и ничего не решает сама."""
    found = _RETURN_PROCEED.fullmatch(item.code)
    if found is None or item.header_unclear or item.code != item.sure:
        return False
    passed = [name.strip().casefold() for name in found[2].split(",")] if found[2].strip() else []
    return passed == [name.casefold() for name in item.param_names]


def _returns_false(item: Routine) -> bool:
    sure = not item.header_unclear and item.code == item.sure
    return sure and _RETURN_FALSE.fullmatch(item.code) is not None


@dataclass(frozen=True, slots=True)
class _Facts:
    """Что в коде метода решает, чем исполнятся обработчики."""

    proceeds: bool | None
    executed: int
    called: int
    leaves: int

    @staticmethod
    def of(code: str) -> "_Facts":
        return _Facts(
            _proceeds(code),
            len(_calls(_EXECUTE, code)),
            len(_calls(_HANDLER_CALL, code)),
            len(_LEAVE.findall(code)),
        )


def _is_doubtful(item: Routine) -> bool:
    """Неизвестно, действует ли метод, или неясная ветка меняет то, что он делает с обработчиками."""
    if item.header_unclear:
        return True
    return item.code != item.sure and _Facts.of(item.code) != _Facts.of(item.sure)


_UNCLEAR = "стоит под условием препроцессора, которое сервер не вычисляет"


@dataclass(slots=True)
class _Choice:
    """Функция выбора обработок: отключён ли он, каким расширением и что о нём сказать."""

    disabled: bool
    extension: str = ""
    note: str = ""


class _Dispatch:
    """Чем исполняются обработчики после наложения расширений.

    `states` — метод исполнителя с вызовами `ВыполнитьОбработчик_*` → `TEXT`, `MODULE` или `UNKNOWN`
    после последней замены; `calls` — сколько таких вызовов в нём у конфигурации; `doubts` — почему
    замена метода не опознана; `unsure` — почему способ не определить, что бы ни меняли расширения.
    """

    def __init__(self, executor: str, register: str | None) -> None:
        self.executor, broken = _by_name(executor)
        self.register, unread = _by_name(register) if register is not None else (None, "")
        self.mode, self.unsure = _mode(executor, self.executor)
        for module, reason in ((EXECUTOR_MODULE, broken), (REGISTER_MODULE, unread)):
            if reason:
                self.unsure = f"{module.as_posix()} конфигурации прочитан не полностью: {reason}"
        self.names: dict[str, str] = {}
        self.calls: dict[str, int] = {}
        self.changed: list[str] = []  # почему прежний способ больше не достоверен
        self.doubts: dict[str, str] = {}
        self.sources: dict[str, str] = {}  # метод → расширение, которое исполняет в нём текст
        self.order: list[str] = []
        self.problems: list[HookProblem] = []
        for key, items in self.executor.items():
            count = max(len(_calls(_HANDLER_CALL, item.code)) for item in items)
            if count:
                self.names[key], self.calls[key] = items[0].name, count
            if count or key == _INITIALIZE or key.startswith(_DISPATCH_PREFIX):
                self._check_base(key, items)
        self.states = {key: UNKNOWN if key in self.doubts else self.mode for key in self.calls}
        self.choices: dict[str, _Choice] = {}
        for key in _SELECTORS:
            items = (self.register or {}).get(key, [])
            self._check_base(key, items)
            self.choices[key] = _Choice(any(_returns_false(item) for item in items))

    def _check_base(self, key: str, items: list[Routine]) -> None:
        """Неясный заголовок не даёт сверить замену; неясное тело замена может перекрыть."""
        name = f"в конфигурации часть метода «{items[0].name}» {_UNCLEAR}" if items else ""
        if any(item.header_unclear for item in items):
            self.unsure = self.unsure or name
        elif key in self.calls:
            if any(_is_doubtful(item) for item in items):
                self.doubts[key] = name
        elif any(item.code != item.sure for item in items):
            self.changed.append(name)

    def apply(self, extension: str, executor: str | None, register: str | None) -> None:
        """Накладывает расширение: неподходящие методы платформа пропускает, прочие действуют."""
        self.order.append(extension)
        for item in self._effective(extension, register, self.register, REGISTER_MODULE):
            key = item.replaces.casefold()
            if key in _SELECTORS and not _returns_previous(item):
                self._choose(extension, item, key)
        for item in self._effective(extension, executor, self.executor, EXECUTOR_MODULE):
            key = item.replaces.casefold()
            if key in self.calls:
                self._replace(extension, item, key)
            elif key == _INITIALIZE or key.startswith(_DISPATCH_PREFIX):
                own = key != _INITIALIZE and _proceeds(item.code) and not _is_doubtful(item)
                if not (own or _returns_previous(item)):
                    self.changed.append(f"расширение «{extension}» заменяет «{item.replaces}»")

    def _choose(self, extension: str, item: Routine, key: str) -> None:
        """Замена функции выбора; отключает его только `Возврат Ложь`."""
        disabled = _returns_false(item)
        note = f"расширение «{extension}» меняет «{item.replaces}»"
        if item.header_unclear or item.code != item.sure:
            note += f": часть метода {_UNCLEAR}"
        self.choices[key] = _Choice(disabled, extension, note)
        if self.mode == TEXT and not disabled:
            self.changed.append(note)
        if self.mode == MODULE and self.register is None and not self.unsure:
            self.unsure = (
                f"в выгрузке конфигурации нет {REGISTER_MODULE.as_posix()}: заголовок "
                f"«{item.replaces}» в расширении «{extension}» сверить не с чем"
            )

    def _replace(self, extension: str, item: Routine, key: str) -> None:
        """Замена метода, который вызывает обработчики."""
        facts, doubtful = _Facts.of(item.code), _is_doubtful(item)
        if facts.proceeds and not (doubtful or facts.executed or facts.called):
            return
        self.sources.pop(key, None)
        self.doubts.pop(key, None)
        self.states[key] = UNKNOWN
        method = f"расширение «{extension}», замена «{item.replaces}»"
        if doubtful:
            self.doubts[key] = f"{method}: часть метода {_UNCLEAR}"
        elif facts.proceeds is not None:
            self.doubts[key] = (
                f"{method}: ПродолжитьВызов выполняется не всегда или вместе со своим исполнением"
            )
        elif facts.executed >= self.calls[key]:
            self.states[key], self.sources[key] = TEXT, extension
        elif not facts.executed and facts.called >= self.calls[key] and self.mode == MODULE:
            self.states[key] = MODULE
        else:
            self.doubts[key] = f"{method}: исполняет не все обработчики этого метода"

    def result(self) -> tuple[str, str]:
        """Способ и причина, если он не опознан."""
        if self.unsure:
            return UNKNOWN, self.unsure
        states = set(self.states.values())
        if self.mode == TEXT:
            # Прежней БСП выбор обработок не нужен, а процедуры вызываются только при отладке.
            if states <= {TEXT} and (not self.changed or len(self.sources) == len(self.calls)):
                return TEXT, ""
            return UNKNOWN, self.changed[0] if self.changed else self._uncovered()
        if states <= {MODULE}:
            notes = [choice.note for choice in self.choices.values() if choice.note]
            changed = [*notes, *self.changed]
            return (UNKNOWN, changed[0]) if changed else (MODULE, "")
        if states != {TEXT}:
            return UNKNOWN, self._uncovered()
        kept = [key for key, choice in self.choices.items() if not choice.disabled]
        if kept:
            notes = [self.choices[key].note for key in kept if self.choices[key].note]
            return UNKNOWN, (
                "расширение исполняет текст правил, но выбор обработок не отключён для "
                + " и ".join(_SELECTORS[key] for key in kept)
                + (f" ({notes[0]})" if notes else "")
            )
        return TEXT, ""

    @property
    def text_extension(self) -> str:
        """Расширения, чьи замены исполняют текст и отключают выбор обработок."""
        if self.mode != MODULE:
            return ""
        acting = {*self.sources.values(), *(item.extension for item in self.choices.values())}
        return ", ".join(name for name in dict.fromkeys(self.order) if name in acting)

    def _uncovered(self) -> str:
        doubt = next(iter(self.doubts.values()), "")
        if doubt and not self.sources:
            return doubt
        names = [self.names[key] for key, state in self.states.items() if state != TEXT]
        shown = ", ".join(f"«{name}»" for name in names[:5])
        more = f" и ещё {len(names) - 5}" if len(names) > 5 else ""
        return (
            f"расширение исполняет текст правил не во всех методах исполнителя: нет {shown}{more}"
        ) + (f" ({doubt})" if doubt else "")

    def _effective(
        self,
        extension: str,
        text: str | None,
        base: dict[str, list[Routine]] | None,
        module: Path,
    ) -> list[Routine]:
        """Замены, которые платформа применит; неподходящие методы попадают в `problems`."""
        found: list[Routine] = []
        routines, broken = _routines(text or "")
        if broken and not self.unsure:
            self.unsure = (
                f"{module.as_posix()} расширения «{extension}» прочитан не полностью: {broken}"
            )
        # Под неясным условием возможна любая из аннотаций, поэтому каждая — отдельный перехват.
        for item in [
            replace(item, annotations=(one,)) for item in routines for one in item.annotations
        ]:
            targets = base.get(item.hooks.casefold(), []) if base is not None else None
            if targets is not None and not targets:
                continue  # Заменяемого метода нет: перехват не действует, остальные — действуют.
            if targets and all(item.signature != target.signature for target in targets):
                # Не подходит ни к одному варианту. Стоит ли метод под условием — уже неважно,
                # но предупреждать можно только о том, который точно есть.
                if not item.header_unclear:
                    self.problems.append(
                        HookProblem(
                            extension,
                            module.as_posix(),
                            item.line,
                            targets[0].name,
                            item.header,
                            targets[0].header,
                        )
                    )
            elif item.replaces:
                found.append(item)
        return found


def _by_name(text: str) -> tuple[dict[str, list[Routine]], str]:
    """Методы по имени и почему модуль прочитан не полностью.

    Описан дважды — ветки препроцессора, выбор между которыми неясен.
    """
    found: dict[str, list[Routine]] = {}
    routines, broken = _routines(text)
    for item in routines:
        found.setdefault(item.name.casefold(), []).append(item)
    return found, broken


def read_handler_modules(roots: Sequence[Path]) -> HandlerModules:
    """Способ исполнения по выгрузке конфигурации и расширениям в порядке наложения."""
    result = HandlerModules()
    dispatch: _Dispatch | None = None
    foreign = ""
    for index, root in enumerate(roots):
        executor = _read(root / EXECUTOR_MODULE)
        if index == 0:
            if executor is not None:
                dispatch = _Dispatch(executor, _read(root / REGISTER_MODULE))
        elif dispatch is not None:
            name = _extension_name(root)
            dispatch.apply(name, executor, _read(root / REGISTER_MODULE))
            redirects = _redirects(root)
            if redirects is None:
                foreign = foreign or f"расширение «{name}» перехватывает «{MANAGER_METHOD}»"
            else:
                result.redirects.update(redirects)
        _read_processors(root / "DataProcessors", result.processors, result.unclear)
    if dispatch is not None:
        result.mode, result.reason = dispatch.result()
        result.problems = dispatch.problems
        if result.mode == MODULE and foreign:
            result.mode, result.reason = UNKNOWN, foreign
        if result.mode == TEXT:
            result.text_extension = dispatch.text_extension
    if result.mode != MODULE:
        result.processors.clear()
        result.redirects.clear()
        result.unclear.clear()
    return result


def _read_processors(
    folder: Path, processors: dict[str, dict[str, str]], unclear: dict[str, list[str]]
) -> None:
    """Дополняет процедуры обработок обмена теми, что есть в этой выгрузке."""
    if not folder.is_dir():
        return
    for description in sorted(folder.glob("*.xml")):
        name = description.stem
        if not name.endswith((EXPORT_SUFFIX, IMPORT_SUFFIX)):
            continue
        procedures = processors.setdefault(name.casefold(), {})
        doubts = set(unclear.get(name.casefold(), ()))
        routines, broken = _routines(_read(folder / name / "Ext" / "ObjectModule.bsl") or "")
        if broken:
            doubts.add(ANY_PROCEDURE)
        for item in routines:
            targets = [method for kind, method in item.annotations if kind in _REPLACING]
            if not item.annotations and item.exported:
                targets = [item.name]
            for target in (method.casefold() for method in targets):
                if item.annotations and target not in procedures:
                    continue
                procedures[target] = body_fingerprint(item.body)
                (doubts.add if item.header_unclear else doubts.discard)(target)
        if doubts:
            unclear[name.casefold()] = sorted(doubts)
        else:
            unclear.pop(name.casefold(), None)


def _extension_name(root: Path) -> str:
    """Имя расширения из его описания; описания нет — имя каталога."""
    path = root / "Configuration.xml"
    if path.is_file():
        name = etree.parse(str(path)).findtext("{*}Configuration/{*}Properties/{*}Name")
        if name and name.strip():
            return name.strip()
    return root.name


def _redirects(root: Path) -> dict[str, str] | None:
    """Обработки, которые подставляет расширение; `None` — перехват чужой, результат неизвестен."""
    path = root / "CommonModules" / MANAGER_MODULE / "Ext" / "Module.bsl"
    if not path.is_file():
        return {}
    code = strip_comments(path.read_text(encoding="utf-8-sig", errors="replace"))
    if MANAGER_METHOD.casefold() not in code.casefold():
        return {}
    found: dict[str, str] = {}
    hooks = list(_HOOK.finditer(code))
    for hook in hooks:
        plan = _HOOK_PLAN.search(hook[1])
        targets = _HOOK_ATTRIBUTE.findall(hook[1])
        if plan is None or not targets:
            return None
        for attribute, name in targets:
            suffix = EXPORT_SUFFIX if attribute == EXPORT_ATTRIBUTE else IMPORT_SUFFIX
            found[(plan[1] + suffix).casefold()] = name
    # Имя метода встретилось, а своей формы перехвата нет: &Вместо, &Перед или вызов из кода.
    return found if hooks else None


def _read(path: Path) -> str | None:
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _mode(executor: str, routines: Mapping[str, Sequence[Routine]]) -> tuple[str, str]:
    """Способ самой конфигурации и причина, если он не опознан."""
    active = server_text(executor.replace("\r\n", "\n").replace("\r", "\n"))
    mode = _executor_mode(bsl_code(active.text))
    if active.unclear and _executor_mode(bsl_code(active.sure)) != mode:
        where = "исполнение обработчиков в исполнителе правил"
        for item in (item for items in routines.values() for item in items):
            sure = "" if item.header_unclear else item.sure
            if _executor_mode(item.code) not in (UNKNOWN, _executor_mode(sure)):
                where = f"в конфигурации исполнение обработчиков в методе «{item.name}»"
                break
        return UNKNOWN, f"{where} {_UNCLEAR}"
    if mode == UNKNOWN:
        return mode, "исполнитель правил не похож ни на прежнюю БСП, ни на БСП 3.1.12.381"
    return mode, ""


def _executor_mode(code: str) -> str:
    if _calls(_EXECUTE_TEXT, code):
        return TEXT
    return MODULE if _CALL_BY_NAME.search(code) else UNKNOWN
