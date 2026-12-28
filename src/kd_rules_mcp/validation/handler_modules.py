"""Обработчики, которые новая БСП берёт не из файла правил, а из обработок конфигурации.

Способ исполнения и процедуры обработок читает `structures/handler_modules.py` при сборке структуры
из выгрузки. `БСП381:N` — строки `КонвертацияОбъектовИнформационныхБаз` в БСП 3.1.12.381.

- `handlers.module_missing` — в конфигурации нет обработки `<План>_Выгрузка` или `<План>_Загрузка`:
  обмен не начнётся, «Не найден менеджер с обработчиками конвертации»
  (`ОбменДаннымиСервер.УстановитьОбработчикиКонвертацииПоИмени`).
- `handlers.module_procedure` — обработка есть, экспортной процедуры обработчика в ней нет: вызов по
  имени (БСП381:14357–14400) кончается ошибкой обработчика.
- `handlers.module_text` — процедура есть, код в ней другой: молча исполнится код конфигурации.
- `handlers.extension_method` — метод расширения, меняющего исполнитель, не подходит к
  конфигурации по параметрам: платформа его пропускает, остальные методы расширения действуют.

Расширение `handlers_extension_build` подставляет вместо типовой обработки свою: сверяется она.

Имена процедур исполнитель складывает так же, как КД (БСП381:5437–5470, 5745–5832, 6689–6705), —
`validation/handlers.py`. Выгрузочные события исполняет база-источник, загрузочные и ПОД —
база-приёмник (БСП381:14105–15110), поэтому стороны проверяются каждая по своей структуре: одна
база пары может исполнять текст правил, другая — свои обработки.
"""

import re
import sqlite3
from collections.abc import Callable, Sequence

from kd_rules_mcp.kd2.model import ExchangeRules
from kd_rules_mcp.structures.db import read_meta
from kd_rules_mcp.structures.handler_modules import (
    EXPORT_SUFFIX,
    IMPORT_SUFFIX,
    MODULE,
    UNKNOWN,
    HandlerModules,
    body_fingerprint,
)
from kd_rules_mcp.validation.address import CONVERSION_ADDRESS
from kd_rules_mcp.validation.handlers import ALGORITHM_EVENT, Handler, collect_handlers
from kd_rules_mcp.validation.report import ValidationReport

MODULE_MISSING = "handlers.module_missing"
MODULE_PROCEDURE = "handlers.module_procedure"
MODULE_TEXT = "handlers.module_text"
EXTENSION_METHOD = "handlers.extension_method"

SOURCE = "источник"
TARGET = "приёмник"

_IMPORT_EVENTS = frozenset(
    {
        "ПередЗагрузкой",
        "ПриЗагрузке",
        "ПослеЗагрузки",
        "ПоследовательностьПолейПоиска",
        "ПередЗагрузкойДанных",
        "ПослеЗагрузкиДанных",
        "ПередЗагрузкойОбъекта",
        "ПослеЗагрузкиОбъекта",
        "ПослеЗагрузкиПараметров",
        "ПослеЗагрузкиПараметра",
        "ПриПолученииИнформацииОбУдалении",
        "ПослеПолученияИнформацииОбУзлахОбмена",
    }
)


def event_side(address: str, event: str) -> str:
    """Какая база исполняет событие; ПОД целиком исполняет приёмник (БСП381:15034–15080)."""
    return TARGET if event in _IMPORT_EVENTS or address.startswith("ПОД ") else SOURCE


def handler_modules(connection: sqlite3.Connection | None) -> HandlerModules | None:
    """Способ исполнения из структуры; `None` — структуры нет или способ не читался."""
    return HandlerModules.load(read_meta(connection)) if connection is not None else None


def executes_modules(connection: sqlite3.Connection | None) -> bool:
    """Достоверно известно, что база исполняет процедуры своих обработок."""
    found = handler_modules(connection)
    return found is not None and found.mode == MODULE


def check_handler_modules(
    rules: ExchangeRules,
    source: sqlite3.Connection | None,
    target: sqlite3.Connection | None,
    enabled: set[tuple[str, str]],
    plan_of: Callable[[sqlite3.Connection], str | None],
) -> ValidationReport:
    """Сверяет обработчики правил с процедурами обработок каждой стороны.

    `enabled` — адрес и событие обработчиков включённых правил; `plan_of` — имя плана обмена этих
    правил в структуре.
    """
    report = ValidationReport()
    handlers = [item for item in collect_handlers(rules) if (item.address, item.event) in enabled]
    events = [item for item in handlers if item.event != ALGORITHM_EVENT]
    algorithms = {
        str(node.code).strip(): str(node.get("Параметры") or "") for node in rules.algorithms()
    }
    for side, connection, suffix in (
        (SOURCE, source, EXPORT_SUFFIX),
        (TARGET, target, IMPORT_SUFFIX),
    ):
        own = [item for item in events if event_side(item.address, item.event) == side]
        if connection is None:
            continue
        modules = handler_modules(connection)
        if own and modules is not None:
            _check_extension_methods(report, side, modules)
        if modules is None or modules.mode == UNKNOWN:
            if own:
                report.skip(MODULE_PROCEDURE, _unknown_reason(side, modules))
            continue
        if modules.mode != MODULE:
            continue
        plan = plan_of(connection)
        if plan is None and not own:
            continue
        if plan is None:
            report.skip(
                MODULE_PROCEDURE,
                f"{side}: код обработчиков исполняется из обработки «<ПланОбмена>{suffix}», а план "
                "обмена этих правил по пути файла не определён",
            )
            continue
        processor = plan.rpartition(".")[2] + suffix
        processor = modules.redirects.get(processor.casefold(), processor)
        _check_side(report, side, own, modules, processor, algorithms)
    return report


def _unknown_reason(side: str, modules: HandlerModules | None) -> str:
    if modules is None:
        return (
            f"{side}: неизвестно, исполняет ли БСП код из файла правил, — структура собрана из "
            "MD83Exp или прежней версией сервера; нужна структура из XML-выгрузки"
        )
    return (
        f"{side}: способ исполнения обработчиков не опознан — исполнитель правил доработан в "
        "конфигурации или расширении"
    ) + (f" ({modules.reason})" if modules.reason else "")


def _check_extension_methods(report: ValidationReport, side: str, modules: HandlerModules) -> None:
    """Одно предупреждение на расширение со всеми методами, которые платформа пропустит."""
    problems: dict[str, list[str]] = {}
    for item in modules.problems:
        problems.setdefault(item.extension, []).append(item.text)
    for extension, texts in problems.items():
        more = f"; и ещё {len(texts) - 3}" if len(texts) > 3 else ""
        report.warning(
            EXTENSION_METHOD,
            CONVERSION_ADDRESS,
            f"Расширение «{extension}» ({side}) не подходит к конфигурации целиком: "
            f"{'; '.join(texts[:3])}{more}. Эти методы платформа пропустит, остальные действуют. "
            "Приведите параметры в копии расширения к конфигурации или возьмите версию расширения "
            "для этой БСП",
        )


def _check_side(
    report: ValidationReport,
    side: str,
    handlers: Sequence[Handler],
    modules: HandlerModules,
    processor: str,
    algorithms: dict[str, str],
) -> None:
    procedures = modules.processor(processor)
    if procedures is None:
        report.warning(
            MODULE_MISSING,
            CONVERSION_ADDRESS,
            f"БСП ({side}) исполняет обработчики не из файла правил, а из обработки конфигурации "
            f"«{processor}», и такой обработки нет: обмен остановится с «Не найден менеджер с "
            f"обработчиками конвертации». Обработчиков на этой стороне: {len(handlers)}",
        )
        return
    unclear = sorted(
        {item.procedure for item in handlers if modules.is_unclear(processor, item.procedure)}
    )
    if unclear:
        more = f" и ещё {len(unclear) - 5}" if len(unclear) > 5 else ""
        report.skip(
            MODULE_PROCEDURE,
            f"{side}: процедуры обработки «{processor}» не сверены: {', '.join(unclear[:5])}{more}"
            " — они стоят под условием препроцессора, которое сервер не вычисляет, или модуль "
            "обработки прочитан не полностью",
        )
    for item in handlers:
        if item.procedure in unclear:
            continue
        found = procedures.get(item.procedure.casefold())
        if found is None:
            report.warning(
                MODULE_PROCEDURE,
                item.address,
                f"«{item.event}» не исполнится: БСП ({side}) вызывает процедуру "
                f"«{item.procedure}» обработки «{processor}», а её там нет — ошибка обработчика",
            )
        elif found not in _fingerprints(item.text, algorithms):
            report.warning(
                MODULE_TEXT,
                item.address,
                f"«{item.event}» из файла не исполнится: БСП ({side}) вызывает процедуру "
                f"«{item.procedure}» обработки «{processor}», и код в ней другой",
            )


def _fingerprints(text: str, algorithms: dict[str, str]) -> set[str]:
    """Отпечатки текста как есть и с вызовами алгоритмов, как их пишет КД в процедуру.

    КД заменяет `Выполнить(Алгоритмы.Имя)` на `Имя (Параметры)` (`ИзмененныйВызовАлгоритмов`,
    reference/kd2-cfg/DataProcessors/ВыгрузкаОбработчиков/Ext/ObjectModule.bsl:1260–1280).
    """
    called = text
    for name, params in algorithms.items():
        pattern = rf"Выполнить\s*\(\s*Алгоритмы\s*\.\s*{re.escape(name)}\s*\)"
        replacement = f"{name}({params})"
        called = re.sub(pattern, lambda _match, new=replacement: new, called, flags=re.IGNORECASE)
    return {body_fingerprint(text), body_fingerprint(called)}
