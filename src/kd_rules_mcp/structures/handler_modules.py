"""Как конфигурация исполняет код обработчиков правил КД 2: из текста правил или из своих обработок.

Исполнитель — модуль объекта `КонвертацияОбъектовИнформационныхБаз`. До БСП 3.1.12.323 включительно
он выполняет текст, прочитанный из правил (`Выполнить(ПКО.ПередВыгрузкой)`, БСП:577). В БСП
3.1.12.381 таких вызовов нет: по имени вызывается процедура обработки `<ПланОбмена>_Выгрузка`
или `<ПланОбмена>_Загрузка` (БСП381:14357–14400, выбор обработки — БСП381:13436–13473), а текст
обработчика из правил только включает вызов (БСП381:5742–5748). `БСП381:N` — строки того же
модуля в БСП 3.1.12.381.

Способ определяется по коду выгрузки, а не по номеру версии: конфигурации с одной и той же
версией БСП бывают доработаны, а граница между сборками 323 и 381 неизвестна.
"""

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from kd_rules_mcp.kd2.bsl_text import bsl_code, literals, strip_comments

EXECUTOR = "КонвертацияОбъектовИнформационныхБаз"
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

_EXECUTE_TEXT = re.compile(r"\bВыполнить\s*\(\s*ПКО\s*\.\s*ПередВыгрузкой\s*\)", re.IGNORECASE)
_CALL_BY_NAME = re.compile(
    r"\bВыполнитьМетодОбъекта\s*\(\s*ОбработкаВыгрузки\s*,\s*ПКО\s*\.\s*ИмяОбработчикаПередВыгрузкой\b",
    re.IGNORECASE,
)
_ROUTINE = re.compile(
    r"^[ \t]*(?:Асинх[ \t]+)?(?:Процедура|Функция|Procedure|Function)[ \t]+(\w+)\s*\(",
    re.IGNORECASE | re.MULTILINE,
)
_ROUTINE_END = re.compile(
    r"^[ \t]*(?:КонецПроцедуры|КонецФункции|EndProcedure|EndFunction)\b",
    re.IGNORECASE | re.MULTILINE,
)
_EXPORT = re.compile(r"\s*(?:Экспорт|Export)\b", re.IGNORECASE)
_ANNOTATION = re.compile(r'&\s*(\w+)\s*\(\s*"(\w+)"\s*\)\s*$')
_REPLACING = frozenset({"вместо", "изменениеиконтроль", "around", "changeandvalidate"})
_HOOK = re.compile(
    rf"&\s*После\s*\(\s*\"{MANAGER_METHOD}\"\s*\)(.*?)^[ \t]*КонецПроцедуры",
    re.IGNORECASE | re.DOTALL | re.MULTILINE,
)
_HOOK_PLAN = re.compile(r"\bСтруктураНастроекОбмена\.ИмяПланаОбмена\s*<>\s*\"(\w+)\"\s*Тогда")
_HOOK_ATTRIBUTE = re.compile(
    rf"\bОбработкаОбменаДанными\.({EXPORT_ATTRIBUTE}|{IMPORT_ATTRIBUTE})\s*=\s*\"(\w+)\"\s*;"
)
_DELETED = re.compile(r"#\s*Удаление\b.*?#\s*КонецУдаления\b", re.IGNORECASE | re.DOTALL)
_INSERT_MARK = re.compile(r"#\s*(?:Вставка|КонецВставки)\b", re.IGNORECASE)
_SPACES = re.compile(r"\s+")
_CONTINUATION = re.compile(r"\s*\n\s*\|")


@dataclass(frozen=True, slots=True)
class Routine:
    """Процедура модуля; `replaces` — метод, который она заменяет в расширяемом модуле."""

    name: str
    body: str
    exported: bool
    replaces: str = ""


@dataclass(slots=True)
class HandlerModules:
    """Способ исполнения и отпечатки экспортных процедур обработок `<План>_Выгрузка/_Загрузка`.

    `processors` — имя обработки → имя процедуры (без учёта регистра) → отпечаток тела.
    `redirects` — имя типовой обработки (без учёта регистра) → имя обработки расширения, которую
    вместо неё подставляет перехват `handlers_extension_build`.
    """

    mode: str = ABSENT
    processors: dict[str, dict[str, str]] = field(default_factory=dict)
    redirects: dict[str, str] = field(default_factory=dict)

    def processor(self, name: str) -> dict[str, str] | None:
        """Процедуры обработки; `None` — обработки в конфигурации нет."""
        return self.processors.get(name.casefold())

    def dump(self) -> str:
        """Значение для meta структуры."""
        return json.dumps(
            {"mode": self.mode, "processors": self.processors, "redirects": self.redirects},
            ensure_ascii=False,
        )

    @staticmethod
    def load(meta: Mapping[str, str]) -> "HandlerModules | None":
        """Из meta структуры; `None` — способ не читался (MD83Exp или прежний кэш)."""
        raw = meta.get(META_KEY)
        if not raw:
            return None
        value = json.loads(raw)
        return HandlerModules(value["mode"], value["processors"], value.get("redirects", {}))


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
    """Процедуры и функции модуля."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    code = bsl_code(text)
    kept = strip_comments(text)
    found: list[Routine] = []
    position = 0
    while (head := _ROUTINE.search(code, position)) is not None:
        close = code.find(")", head.end())
        end = _ROUTINE_END.search(code, close) if close >= 0 else None
        if end is None:
            break
        # Значение параметра по умолчанию скобок не содержит: первая `)` закрывает список.
        export = _EXPORT.match(code, close + 1)
        start = export.end() if export else close + 1
        annotation = _ANNOTATION.search(kept[position : head.start()].rstrip())
        replaces = ""
        if annotation is not None and annotation[1].casefold() in _REPLACING:
            replaces = annotation[2]
        body = text[start : end.start()]
        if replaces:
            body = _INSERT_MARK.sub("", _DELETED.sub("", body))
        intercepts = annotation is not None and not replaces
        # &Перед и &После дополняют метод, а не дают своё имя: вызвать их по имени нельзя.
        if not intercepts:
            found.append(Routine(head[1], body, export is not None, replaces))
        position = end.end()
    return found


def read_handler_modules(roots: Sequence[Path]) -> HandlerModules:
    """Способ исполнения по выгрузке конфигурации и расширениям в порядке наложения."""
    result = HandlerModules()
    for index, root in enumerate(roots):
        folder = root / "DataProcessors"
        executor = _module(folder / EXECUTOR)
        if index == 0:
            if executor is not None:
                result.mode = _mode(executor)
        elif executor and any(
            item.replaces.casefold().startswith(("выполнитьобработчик_", "инициализироватьобработки"))
            for item in read_routines(executor)
        ):
            # Расширение меняет сам вызов обработчиков: что исполнится, по коду базы не видно.
            result.mode = UNKNOWN
        if index and result.mode == MODULE:
            redirects = _redirects(root)
            if redirects is None:
                result.mode = UNKNOWN
            else:
                result.redirects.update(redirects)
        if not folder.is_dir():
            continue
        for description in sorted(folder.glob("*.xml")):
            name = description.stem
            if not name.endswith((EXPORT_SUFFIX, IMPORT_SUFFIX)):
                continue
            procedures = result.processors.setdefault(name.casefold(), {})
            for item in read_routines(_module(folder / name) or ""):
                if item.replaces:
                    if item.replaces.casefold() in procedures:
                        procedures[item.replaces.casefold()] = body_fingerprint(item.body)
                elif item.exported:
                    procedures[item.name.casefold()] = body_fingerprint(item.body)
    if result.mode != MODULE:
        result.processors.clear()
        result.redirects.clear()
    return result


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


def _module(folder: Path) -> str | None:
    path = folder / "Ext" / "ObjectModule.bsl"
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _mode(executor: str) -> str:
    code = bsl_code(executor)
    if _EXECUTE_TEXT.search(code):
        return TEXT
    return MODULE if _CALL_BY_NAME.search(code) else UNKNOWN
