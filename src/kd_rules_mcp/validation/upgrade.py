"""Сличение двух проверок правил, затронутые правила и упоминания удалённого.

Модуль не обращается к сервису: на вход — отчёты `ValidationReport`, модель правил и
соединения структур. Ключи `compare_structures` разбираются здесь в одном месте.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from kd_rules_mcp.kd2.bsl_text import strip_comments
from kd_rules_mcp.kd2.model import ExchangeRules, Node, RegistrationRules, RulesDocument, rule_code
from kd_rules_mcp.structures.queries import _STUB_TYPE_NAMES, StructureDiff
from kd_rules_mcp.structures.xmldump import KINDS
from kd_rules_mcp.validation.address import (
    pks_address,
    pks_segments,
    pkz_address,
    pro_addresses,
    rule_address,
    side_name,
    walk_pkz,
)
from kd_rules_mcp.validation.handlers import collect_handlers
from kd_rules_mcp.validation.report import Issue, Skipped, ValidationReport
from kd_rules_mcp.validation.structure import (
    Property,
    Structure,
    StructureObject,
    child_scope,
    is_plain_group,
)

SOURCE = "source"
TARGET = "target"
USED_LIMIT = 20
UNUSED_LIMIT = 5
UNUSED_TYPE_LIMIT = 2
TYPE_LIMIT = 5
FRAGMENT_LIMIT = 120
MISSING_SHOWN = 10

_PLAN_CONTENT_ITEM = "ЭлементСоставаПланаОбмена"
_CONSTANTS_KIND = "НаборКонстант"
_QUALIFIER_INTS = ("number_length", "number_precision", "string_length")
_QUALIFIER_FLAGS = ("number_nonnegative", "string_fixed")
_REGISTER_KINDS = frozenset(
    {"РегистрСведений", "РегистрНакопления", "РегистрБухгалтерии", "РегистрРасчета"}
)
_ENUM_KINDS = frozenset({"Перечисление"})
_CONSTANT_HEADS = frozenset(
    {"константа", "константы", "константынабор", "константаменеджерзначения"}
)
_RU_SOURCE = "Источник"
_RU_TARGET = "Приемник"
_SIDE_RU = {SOURCE: _RU_SOURCE, TARGET: _RU_TARGET}

# Сторона обработчика по ключу EVENT_AREAS. Тест сверяет, что ключи совпадают.
EVENT_SIDES: dict[tuple[str, str], str] = {
    ("exchange_rules", "ПередВыгрузкойДанных"): SOURCE,
    ("exchange_rules", "ПередВыгрузкойОбъекта"): SOURCE,
    ("exchange_rules", "ПередКонвертациейОбъекта"): SOURCE,
    ("exchange_rules", "ПослеВыгрузкиОбъекта"): SOURCE,
    ("exchange_rules", "ПослеВыгрузкиДанных"): SOURCE,
    ("exchange_rules", "ПередОтправкойИнформацииОбУдалении"): SOURCE,
    ("exchange_rules", "ПередПолучениемИзмененныхОбъектов"): SOURCE,
    ("exchange_rules", "ПередЗагрузкойДанных"): TARGET,
    ("exchange_rules", "ПослеЗагрузкиДанных"): TARGET,
    ("exchange_rules", "ПередЗагрузкойОбъекта"): TARGET,
    ("exchange_rules", "ПослеЗагрузкиОбъекта"): TARGET,
    ("exchange_rules", "ПриПолученииИнформацииОбУдалении"): TARGET,
    ("exchange_rules", "ПослеЗагрузкиПравилОбмена"): "both",
    ("exchange_rules", "ПослеЗагрузкиПараметров"): "both",
    ("exchange_rules", "ПослеПолученияИнформацииОбУзлахОбмена"): "both",
    ("pko", "ПередВыгрузкой"): SOURCE,
    ("pko", "ПриВыгрузке"): SOURCE,
    ("pko", "ПослеВыгрузки"): SOURCE,
    ("pko", "ПослеВыгрузкиВФайл"): SOURCE,
    ("pko", "ПередЗагрузкой"): TARGET,
    ("pko", "ПриЗагрузке"): TARGET,
    ("pko", "ПослеЗагрузки"): TARGET,
    ("pko", "ПоследовательностьПолейПоиска"): TARGET,
    ("pks", "ПередВыгрузкой"): SOURCE,
    ("pks", "ПриВыгрузке"): SOURCE,
    ("pks", "ПослеВыгрузки"): SOURCE,
    ("pks_group", "ПередОбработкойВыгрузки"): SOURCE,
    ("pks_group", "ПередВыгрузкой"): SOURCE,
    ("pks_group", "ПриВыгрузке"): SOURCE,
    ("pks_group", "ПослеВыгрузки"): SOURCE,
    ("pks_group", "ПослеОбработкиВыгрузки"): SOURCE,
    ("pvd", "ПередОбработкойПравила"): SOURCE,
    ("pvd", "ПередВыгрузкойОбъекта"): SOURCE,
    ("pvd", "ПослеВыгрузкиОбъекта"): SOURCE,
    ("pvd", "ПослеОбработкиПравила"): SOURCE,
    ("pod", "ПередОбработкойПравила"): TARGET,
    ("pod", "ПослеОбработкиПравила"): TARGET,
    ("pod", "ПередУдалениемОбъекта"): TARGET,
    ("parameter", "ПослеЗагрузкиПараметра"): "both",
}

_PREFIX_KIND = {
    "Конвертация": "exchange_rules",
    "ПКО": "pko",
    "ПКС": "pks",
    "ПКГС": "pks_group",
    "ПВД": "pvd",
    "ПОД": "pod",
    "Параметры": "parameter",
    "Алгоритм": "algorithm",
    "ПРО": "pro",
}

_KIND_MANAGER = {info[1]: info[2] for info in KINDS.values()}
_KIND_TYPE_HEAD = {info[1]: info[4].rstrip(".") for info in KINDS.values()}
_IDENT = r"0-9A-Za-zА-Яа-яЁё_"
_WORD_START = rf"(?<![{_IDENT}])"
_SEP = r"[\s|]*\.[\s|]*"
_PAIR = re.compile(rf"{_WORD_START}([{_IDENT}]+){_SEP}([{_IDENT}]+)", re.IGNORECASE)
_THIRD = re.compile(rf"{_SEP}([{_IDENT}]+)", re.IGNORECASE)
_LEAF = re.compile(rf"{_SEP}([{_IDENT}]+)")
_ROOT = re.compile(rf"(?<![{_IDENT}.])(?:Источник|Объект)[\s|]*$", re.IGNORECASE)
_CALL = re.compile(r"\s*\(")
_LITERAL = re.compile(r'"(?:[^"]|"")*"?')
_BRACKET = re.compile(rf'\[\s*"([{_IDENT}]+)"\s*\]', re.IGNORECASE)
_WORD = re.compile(rf"[{_IDENT}]+")
_VALUE_FORMS = {
    "Перечисление": ("Перечисление", "Перечисления", "ПеречислениеСсылка"),
    "Справочник": ("Справочник", "Справочники", "СправочникСсылка"),
    "ПланСчетов": ("ПланСчетов", "ПланыСчетов", "ПланСчетовСсылка"),
    "ПланВидовХарактеристик": (
        "ПланВидовХарактеристик",
        "ПланыВидовХарактеристик",
        "ПланВидовХарактеристикСсылка",
    ),
    "ПланВидовРасчета": ("ПланВидовРасчета", "ПланыВидовРасчета", "ПланВидовРасчетаСсылка"),
    "ПланОбмена": ("ПланОбмена", "ПланыОбмена", "ПланОбменаСсылка"),
    "Документ": ("Документ", "Документы", "ДокументСсылка"),
    "БизнесПроцесс": ("БизнесПроцесс", "БизнесПроцессы", "БизнесПроцессСсылка"),
    "Задача": ("Задача", "Задачи", "ЗадачаСсылка"),
}
_CONSTANT_FORMS = ("Константы", "Константа", "КонстантаМенеджерЗначения")


@dataclass(frozen=True, slots=True)
class StructureKey:
    """Разобранный ключ `compare_structures`."""

    object_key: str
    path: str = ""
    kind: str = ""
    extra: str = ""
    parent_kind: str = ""
    is_value: bool = False
    raw: str = ""


@dataclass(frozen=True, slots=True)
class PropSnap:
    """Свойство объекта: путь, вид родителя, вид и состав типа."""

    path: str
    kind: str
    parent_kind: str
    types: tuple[str, ...]
    qualifiers: tuple[tuple[str, Any], ...]
    extra: str = ""

    @property
    def key(self) -> tuple[str, str, str, str]:
        return (self.path, self.parent_kind, self.kind, self.extra)


# Объекты структуры: по `Вид.Имя`, по имени типа, по одному имени.
_ObjectIndex = tuple[dict[str, sqlite3.Row], dict[str, sqlite3.Row], dict[str, list[sqlite3.Row]]]


class SideReader:
    """Чтение структуры одной стороны с памятью на время одного вызова.

    Память живёт вместе с объектом, а не в модуле: по `id()` закрытого соединения новое
    получило бы чужие свойства.
    """

    def __init__(self, conn: sqlite3.Connection) -> None:
        conn.row_factory = sqlite3.Row
        self.conn = conn
        self.property_reads = 0
        self._objects: _ObjectIndex | None = None
        self._properties: dict[int, dict[tuple[str, str, str, str], PropSnap]] = {}
        self._structure: Structure | None = None
        self._type_sets: dict[int, tuple[str, ...]] | None = None
        self._constants_key: str | None = None
        self._constants_read = False

    def find(self, name: str) -> sqlite3.Row | None:
        """Объект по имени или типу (`find_object`), None — не найден или неоднозначен."""
        if self._objects is None:
            self._objects = self._read_objects()
        by_key, by_type, by_name = self._objects
        row = by_key.get(name) or by_type.get(name)
        if row is not None or "." in name:
            return row
        same = by_name.get(name, [])
        return same[0] if len(same) == 1 else None

    def _read_objects(self) -> _ObjectIndex:
        """Все объекты одним чтением: `find_object` просматривает таблицу на каждое имя."""
        by_key: dict[str, sqlite3.Row] = {}
        by_type: dict[str, sqlite3.Row] = {}
        by_name: dict[str, list[sqlite3.Row]] = defaultdict(list)
        for row in self.conn.execute(
            "SELECT id, kind, name, type_name FROM objects WHERE is_group = 0 ORDER BY id"
        ):
            if row["type_name"] in _STUB_TYPE_NAMES:
                continue
            by_key.setdefault(f"{row['kind']}.{row['name']}", row)
            by_type.setdefault(str(row["type_name"]), row)
            by_name[str(row["name"])].append(row)
        return by_key, by_type, by_name

    def structure(self) -> Structure:
        """Индекс проверок: свойства ищутся так же, как в `rules_validate`."""
        if self._structure is None:
            self._structure = Structure.load(self.conn)
        return self._structure

    def constants_key(self) -> str | None:
        """Ключ объекта, свойства которого — константы конфигурации."""
        if not self._constants_read:
            row = self.conn.execute(
                "SELECT kind, name FROM objects WHERE kind = ? AND is_group = 0 LIMIT 1",
                (_CONSTANTS_KIND,),
            ).fetchone()
            self._constants_key = None if row is None else f"{row['kind']}.{row['name']}"
            self._constants_read = True
        return self._constants_key

    def constant_exists(self, name: str) -> bool:
        key = self.constants_key()
        return key is not None and _constant_prop(self.properties(key), name) is not None

    def properties(self, object_key: str) -> dict[tuple[str, str, str, str], PropSnap]:
        """Свойства объекта по ключу «путь, вид родителя, вид, тип элемента состава»."""
        found = self.find(object_key)
        if found is None:
            return {}
        object_id = int(found["id"])
        cached = self._properties.get(object_id)
        if cached is not None:
            return cached
        self.property_reads += 1
        type_sets = self._types()
        sql = (
            "SELECT p.path, p.kind, COALESCE(parent.kind, '') AS parent_kind, p.type_set_id, "
            "p.number_length, p.number_precision, p.number_nonnegative, "
            "p.string_length, p.string_fixed, p.date_parts "
            "FROM properties AS p LEFT JOIN properties AS parent ON parent.id = p.parent_id "
            "WHERE p.object_id = ?"
        )
        index: dict[tuple[str, str, str, str], PropSnap] = {}
        for row in self.conn.execute(sql, (object_id,)):
            set_id = row["type_set_id"]
            types = type_sets.get(int(set_id), ()) if set_id is not None else ()
            extra = ("\n".join(types) or "?") if row["kind"] == _PLAN_CONTENT_ITEM else ""
            snap = PropSnap(
                str(row["path"]),
                str(row["kind"]),
                str(row["parent_kind"]),
                types,
                _qualifier_signature(row, types),
                extra,
            )
            index[snap.key] = snap
        self._properties[object_id] = index
        return index

    def _types(self) -> dict[int, tuple[str, ...]]:
        if self._type_sets is None:
            self._type_sets = {
                int(row["id"]): tuple(str(row["types"]).split("\n")) if row["types"] else ()
                for row in self.conn.execute("SELECT id, types FROM type_sets")
            }
        return self._type_sets


Sides = Mapping[str, SideReader | None]


@dataclass(slots=True)
class DiffIndex:
    """Удалённые объекты и значения `compare_structures`, разложенные по объектам."""

    removed_objects: set[str]
    removed_values: dict[str, list[str]]
    added_values: dict[str, list[str]]

    @classmethod
    def build(cls, diff: StructureDiff) -> DiffIndex:
        def by_object(keys: Sequence[str]) -> dict[str, list[str]]:
            found: dict[str, list[str]] = defaultdict(list)
            for key in keys:
                parsed = parse_structure_key(key)
                found[parsed.object_key].append(parsed.path)
            return dict(found)

        return cls(
            set(diff.removed_objects), by_object(diff.removed_values), by_object(diff.added_values)
        )


@dataclass(slots=True)
class IssueDiff:
    """Разница замечаний двух прогонов."""

    new: list[dict[str, Any]] = field(default_factory=list)
    changed: list[dict[str, Any]] = field(default_factory=list)
    gone: list[dict[str, Any]] = field(default_factory=list)
    same: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class ScanNotes:
    """Предупреждения обзора: сторона без структуры, объекты вне прежней структуры, повтор кода."""

    missing_sides: list[str] = field(default_factory=list)
    missing_objects: dict[str, list[tuple[str, str]]] = field(
        default_factory=lambda: {SOURCE: [], TARGET: []}
    )
    seen_missing: set[tuple[str, str, str]] = field(default_factory=set)
    duplicate_codes: list[str] = field(default_factory=list)

    def miss(self, side: str, address: str, name: str) -> None:
        mark = (side, address, name)
        if mark in self.seen_missing:
            return
        self.seen_missing.add(mark)
        self.missing_objects[side].append((address, name))

    def warnings(self) -> list[str]:
        rows: list[str] = []
        for side in self.missing_sides:
            title = "источника" if side == SOURCE else "приёмника"
            rows.append(
                f"Нет структуры {title}: затронутые правила и упоминания "
                "по этой стороне не считались"
            )
        for side in (SOURCE, TARGET):
            items = self.missing_objects[side]
            if not items:
                continue
            title = "источника" if side == SOURCE else "приёмника"
            shown = ", ".join(f"{address} — {name}" for address, name in items[:MISSING_SHOWN])
            extra = "" if len(items) <= MISSING_SHOWN else f" и ещё {len(items) - MISSING_SHOWN}"
            rows.append(
                f"Объекты стороны {title} не найдены в прежней структуре: "
                f"{len(items)} ({shown}{extra})"
            )
        if self.duplicate_codes:
            listed = ", ".join(self.duplicate_codes[:MISSING_SHOWN])
            rows.append(f"Повтор кода ПКО: {listed}. Ссылка ПВД берёт первое ПКО с этим кодом")
        return rows


def parse_structure_key(key: str) -> StructureKey:
    """Ключ объекта `Вид.Имя`, значения `Вид.Имя|имя` или свойства `Вид.Имя|путь|вид`.

    У элемента состава плана обмена четвёртая часть — тип, у прочих свойств — вид родителя
    (есть только у ключа, который без него неоднозначен).
    """
    object_key, *rest = key.split("|")
    if not rest:
        return StructureKey(object_key, raw=key)
    if len(rest) == 1:
        return StructureKey(object_key, path=rest[0], is_value=True, raw=key)
    path, kind, *tail = rest
    extra = tail.pop(0) if tail and kind == _PLAN_CONTENT_ITEM else ""
    parent_kind = tail[0] if tail else ""
    return StructureKey(object_key, path, kind, extra, parent_kind, raw=key)


def diff_reports(old: ValidationReport, new: ValidationReport) -> IssueDiff:
    """Сличает замечания по `(check, address)` и отдельно — невыполненные проверки."""
    result = IssueDiff(skipped=_diff_skipped(old.skipped, new.skipped))
    old_groups = _group_issues(old.issues)
    new_groups = _group_issues(new.issues)
    for key in sorted(set(old_groups) | set(new_groups)):
        _diff_key(old_groups.get(key, []), new_groups.get(key, []), result)
    result.new.sort(key=_issue_sort)
    result.changed.sort(key=lambda row: (row["check"], row["address"], row["new_message"]))
    result.gone.sort(key=_issue_sort)
    result.same.sort(key=_issue_sort)
    return result


def _group_issues(issues: Sequence[Issue]) -> dict[tuple[str, str], list[Issue]]:
    grouped: dict[tuple[str, str], list[Issue]] = defaultdict(list)
    for issue in issues:
        grouped[(issue.check, issue.address)].append(issue)
    return grouped


def _issue_sort(row: Mapping[str, Any]) -> tuple[str, str, str, str]:
    return (str(row["check"]), str(row["address"]), str(row["level"]), str(row["message"]))


def _remainder_sort(issue: Issue) -> tuple[str, str]:
    return (issue.level.value, issue.message)


def _diff_key(old: list[Issue], new: list[Issue], result: IssueDiff) -> None:
    old_left = list(old)
    new_left = list(new)
    matched = Counter((item.level.value, item.message) for item in old_left) & Counter(
        (item.level.value, item.message) for item in new_left
    )
    for signature, count in matched.items():
        sample = next(item for item in old_left if (item.level.value, item.message) == signature)
        for _ in range(count):
            result.same.append(sample.to_dict())
        old_left = _drop_signature(old_left, signature, count)
        new_left = _drop_signature(new_left, signature, count)
    old_left.sort(key=_remainder_sort)
    new_left.sort(key=_remainder_sort)
    paired = min(len(old_left), len(new_left))
    for index in range(paired):
        before, after = old_left[index], new_left[index]
        result.changed.append(
            {
                "check": after.check,
                "address": after.address,
                "old_level": before.level.value,
                "old_message": before.message,
                "new_level": after.level.value,
                "new_message": after.message,
            }
        )
    for item in new_left[paired:]:
        result.new.append(item.to_dict())
    for item in old_left[paired:]:
        result.gone.append(item.to_dict())


def _drop_signature(items: list[Issue], signature: tuple[str, str], count: int) -> list[Issue]:
    kept: list[Issue] = []
    left = count
    for item in items:
        if left and (item.level.value, item.message) == signature:
            left -= 1
            continue
        kept.append(item)
    return kept


def _diff_skipped(old: Sequence[Skipped], new: Sequence[Skipped]) -> list[dict[str, str]]:
    old_pairs = {(item.check, item.reason) for item in old}
    new_pairs = {(item.check, item.reason) for item in new}
    rows: list[dict[str, str]] = []
    for check, reason in sorted(old_pairs | new_pairs):
        in_old = (check, reason) in old_pairs
        in_new = (check, reason) in new_pairs
        if in_old and in_new:
            run = "both"
        elif in_old:
            run = "old"
        else:
            run = "new"
        rows.append({"check": check, "reason": reason, "run": run})
    return rows


def skipped_only(skipped: Sequence[Mapping[str, str]], run: str) -> list[str]:
    """Имена проверок, у которых есть пара «проверка, причина» только в указанном прогоне."""
    found: list[str] = []
    seen: set[str] = set()
    for item in skipped:
        if item.get("run") != run:
            continue
        check = item["check"]
        if check not in seen:
            seen.add(check)
            found.append(check)
    return found


def skipped_both_only(skipped: Sequence[Mapping[str, str]]) -> list[str]:
    """Проверки, пропущенные в обоих прогонах и ни разу только в одном."""
    both = set(skipped_only(skipped, "both"))
    partial = set(skipped_only(skipped, "old")) | set(skipped_only(skipped, "new"))
    return [check for check in skipped_only(skipped, "both") if check in both - partial]


def affected_rules(
    document: RulesDocument,
    diffs: Mapping[str, StructureDiff | None],
    old_sides: Sides,
    new_sides: Sides,
    warnings: list[str],
    notes: ScanNotes | None = None,
) -> list[dict[str, Any]]:
    """Правила, чьи объекты удалены или изменены между структурами."""
    scan = notes if notes is not None else ScanNotes()
    indexes = {side: DiffIndex.build(diff) for side, diff in diffs.items() if diff is not None}
    if isinstance(document, RegistrationRules):
        rows = _affected_registration(document, indexes, old_sides, new_sides, scan)
    elif isinstance(document, ExchangeRules):
        rows = _affected_exchange(document, indexes, old_sides, new_sides, scan)
    else:
        rows = []
    rows.sort(key=_affected_sort)
    if notes is None:
        warnings.extend(scan.warnings())
    return rows


def _affected_sort(row: Mapping[str, Any]) -> tuple[int, str, str]:
    if row.get("object_removed"):
        rank = 0
    elif _used_break(row):
        rank = 1
    else:
        rank = 2
    return (rank, str(row["address"]), str(row["side"]))


def _used_break(row: Mapping[str, Any]) -> bool:
    buckets = (
        row.get("removed", []),
        row.get("changed", []),
        row.get("values_removed", []),
    )
    return any(item.get("used_by") for bucket in buckets for item in bucket)


def row_is_affected_used(row: Mapping[str, Any]) -> bool:
    """Строка с удалённым объектом или используемым удалением либо изменением."""
    return bool(row.get("object_removed")) or _used_break(row)


def _affected_exchange(
    rules: ExchangeRules,
    diffs: Mapping[str, DiffIndex],
    old_sides: Sides,
    new_sides: Sides,
    notes: ScanNotes,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    pko_by_code, duplicates = _pko_index(rules)
    notes.duplicate_codes.extend(duplicates)
    for pko in rules.pko():
        address = rule_address(pko)
        disabled = pko.attrs.get("Отключить") is True
        uses = _pko_uses(pko, old_sides)
        for side, tag in ((SOURCE, _RU_SOURCE), (TARGET, _RU_TARGET)):
            type_name = str(pko.get(tag)).strip()
            if not type_name:
                continue
            row = _affected_object(
                address,
                side,
                type_name,
                diffs.get(side),
                old_sides.get(side),
                new_sides.get(side),
                uses[side],
                disabled,
                notes,
            )
            if row is not None:
                rows.append(row)
    for pvd, disabled in _walk_disabled(rules, "ПравилаВыгрузкиДанных"):
        address = rule_address(pvd)
        names: list[str] = []
        selection = str(pvd.get("ОбъектВыборки")).strip()
        if selection:
            names.append(selection)
        code = str(pvd.get("КодПравилаКонвертации")).strip()
        pko = pko_by_code.get(rule_code(code)) if code else None
        if pko is not None:
            source_type = str(pko.get(_RU_SOURCE)).strip()
            if source_type and source_type not in names:
                names.append(source_type)
        seen: set[str] = set()
        for name in names:
            row = _affected_object(
                address,
                SOURCE,
                name,
                diffs.get(SOURCE),
                old_sides.get(SOURCE),
                new_sides.get(SOURCE),
                _empty_uses(),
                disabled or pvd.attrs.get("Отключить") is True,
                notes,
            )
            if row is None or str(row["object"]) in seen:
                continue
            seen.add(str(row["object"]))
            rows.append(row)
    for pod, disabled in _walk_disabled(rules, "ПравилаОчисткиДанных"):
        selection = str(pod.get("ОбъектВыборки")).strip()
        if not selection:
            continue
        row = _affected_object(
            rule_address(pod),
            TARGET,
            selection,
            diffs.get(TARGET),
            old_sides.get(TARGET),
            new_sides.get(TARGET),
            _empty_uses(),
            disabled or pod.attrs.get("Отключить") is True,
            notes,
        )
        if row is not None:
            rows.append(row)
    return rows


def _affected_registration(
    rules: RegistrationRules,
    diffs: Mapping[str, DiffIndex],
    old_sides: Sides,
    new_sides: Sides,
    notes: ScanNotes,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    nodes = rules.rules()
    addresses = pro_addresses(nodes)
    plan_uses = _empty_uses()
    for node, address in zip(nodes, addresses, strict=True):
        name = str(node.values.get("ОбъектМетаданныхИмя", "")).strip()
        uses = _pro_uses(node, address)
        _merge_uses(plan_uses, _pro_plan_uses(node, address))
        if not name:
            continue
        row = _affected_object(
            address,
            SOURCE,
            name,
            diffs.get(SOURCE),
            old_sides.get(SOURCE),
            new_sides.get(SOURCE),
            uses,
            node.attrs.get("Отключить") is True,
            notes,
        )
        if row is not None:
            rows.append(row)
    plan_name = rules.exchange_plan.strip()
    if plan_name:
        row = _affected_object(
            f"ПланОбмена «{plan_name}»",
            SOURCE,
            f"ПланОбмена.{plan_name}",
            diffs.get(SOURCE),
            old_sides.get(SOURCE),
            new_sides.get(SOURCE),
            plan_uses,
            False,
            notes,
        )
        if row is not None:
            rows.append(row)
    return rows


def _empty_uses() -> dict[str, Any]:
    return {"properties": {}, "values": {}, "disabled": {}}


def _pko_index(rules: ExchangeRules) -> tuple[dict[str, Node], list[str]]:
    by_code: dict[str, Node] = {}
    seen: Counter[str] = Counter()
    duplicates: list[str] = []
    for pko in rules.pko():
        code = rule_code(pko.code)
        seen[code] += 1
        by_code.setdefault(code, pko)
        if seen[code] == 2:
            duplicates.append(code)
    return by_code, duplicates


def _walk_disabled(rules: ExchangeRules, tag: str) -> Iterator[tuple[Node, bool]]:
    section = rules.root.child(tag)
    if section is None:
        return
    yield from _walk_disabled_items(section, False)


def _walk_disabled_items(container: Node, inherited: bool) -> Iterator[tuple[Node, bool]]:
    for item in container.items:
        flag = inherited or item.attrs.get("Отключить") is True
        if item.is_group:
            yield from _walk_disabled_items(item, flag)
        else:
            yield item, flag


def _pko_uses(pko: Node, old_sides: Sides) -> dict[str, dict[str, Any]]:
    """Свойства и значения ПКО: использование ищет проверка по прежней структуре."""
    properties: dict[str, dict[tuple[str, str, str], list[str]]] = {SOURCE: {}, TARGET: {}}
    disabled: dict[str, dict[tuple[str, str, str], list[str]]] = {SOURCE: {}, TARGET: {}}
    values: dict[str, dict[str, list[str]]] = {SOURCE: {}, TARGET: {}}
    # Ключи сторон — как в проверках: область детей группы считает `child_scope`.
    readers = {tag: old_sides.get(side) for side, tag in _SIDE_RU.items()}
    structures = {
        side: None if reader is None else reader.structure() for side, reader in readers.items()
    }
    objects: dict[str, StructureObject | None] = {_RU_SOURCE: None, _RU_TARGET: None}
    for side in (_RU_SOURCE, _RU_TARGET):
        type_name = str(pko.get(side)).strip()
        structure = structures[side]
        if structure is not None and type_name:
            objects[side] = structure.get(type_name)
            if objects[side] is None:
                reader = readers[side]
                found = None if reader is None else reader.find(type_name)
                if found is not None:
                    objects[side] = structure.get(str(found["type_name"]))
    container = pko.child("Свойства")
    if container is not None:
        _collect_pks_uses(
            pko,
            container,
            objects,
            {_RU_SOURCE: "", _RU_TARGET: ""},
            {_RU_SOURCE: "", _RU_TARGET: ""},
            "",
            properties,
            disabled,
            structures,
            False,
        )
    pkz_root = pko.child("Значения")
    if pkz_root is not None:
        for pkz in walk_pkz(pkz_root):
            address = pkz_address(pko.code, str(pkz.get(_RU_SOURCE)))
            for side, tag in ((SOURCE, _RU_SOURCE), (TARGET, _RU_TARGET)):
                name = str(pkz.get(tag)).strip()
                if name:
                    values[side].setdefault(name, []).append(address)
    return {
        SOURCE: {
            "properties": properties[SOURCE],
            "values": values[SOURCE],
            "disabled": disabled[SOURCE],
        },
        TARGET: {
            "properties": properties[TARGET],
            "values": values[TARGET],
            "disabled": disabled[TARGET],
        },
    }


def _collect_pks_uses(
    pko: Node,
    container: Node,
    objects: dict[str, StructureObject | None],
    prefixes: dict[str, str],
    parent_kinds: dict[str, str],
    address_prefix: str,
    properties: dict[str, dict[tuple[str, str, str], list[str]]],
    disabled_uses: dict[str, dict[tuple[str, str, str], list[str]]],
    structures: dict[str, Structure | None],
    inherited_disabled: bool,
) -> None:
    for segment, item in zip(pks_segments(container), container.items, strict=True):
        path = f"{address_prefix}{segment}"
        address = pks_address(pko.code, path)
        disabled = inherited_disabled or item.attrs.get("Отключить") is True
        found: dict[str, Property | None] = {_RU_SOURCE: None, _RU_TARGET: None}
        uses = disabled_uses if disabled else properties
        for side, tag in _SIDE_RU.items():
            name = side_name(item, tag)
            structure, obj = structures[tag], objects[tag]
            if not name or structure is None or obj is None:
                continue
            child = item.child(tag)
            group_kind = (
                str(child.attrs.get("Вид", "")) if child is not None and item.is_group else ""
            )
            full_path = f"{prefixes[tag]}{name}"
            prop = structure.find(obj, full_path, parent_kinds[tag], group_kind)
            if prop is None:
                continue
            found[tag] = prop
            uses[side].setdefault((full_path, parent_kinds[tag], prop.kind), []).append(address)
        if not item.is_group:
            continue
        sub_objects, sub_prefixes, sub_kinds = child_scope(
            structures, item, objects, prefixes, parent_kinds, found
        )
        if found[_RU_SOURCE] is None and sub_kinds[_RU_SOURCE] and not is_plain_group(item):
            # Источник группы пуст: коллекцию исполнитель берёт по имени приёмника.
            key = (
                sub_prefixes[_RU_SOURCE].removesuffix("."),
                parent_kinds[_RU_SOURCE],
                sub_kinds[_RU_SOURCE],
            )
            uses[SOURCE].setdefault(key, []).append(address)
        _collect_pks_uses(
            pko,
            item,
            sub_objects,
            sub_prefixes,
            sub_kinds,
            f"{path}/",
            properties,
            disabled_uses,
            structures,
            disabled,
        )


def _pro_uses(node: Node, address: str) -> dict[str, Any]:
    uses = _empty_uses()
    for path in _pro_object_paths(node):
        key = (path, "", "")
        uses["properties"].setdefault(key, []).append(address)
        head = path.split(".", 1)[0]
        if head != path:
            uses["properties"].setdefault((head, "", ""), []).append(address)
    return uses


def _pro_plan_uses(node: Node, address: str) -> dict[str, Any]:
    uses = _empty_uses()
    mode = str(node.get("РеквизитРежимаВыгрузки")).strip()
    if mode:
        uses["properties"].setdefault((mode, "", ""), []).append(address)
    container = node.child("ОтборПоСвойствамПланаОбмена")
    if container is None:
        return uses
    for item in container.walk():
        raw = str(item.get("СвойствоПланаОбмена")).strip()
        path = _plan_property_path(raw)
        if path:
            uses["properties"].setdefault((path, "", ""), []).append(address)
    return uses


def _pro_object_paths(node: Node) -> list[str]:
    found: list[str] = []
    for tag in ("ОтборПоСвойствамОбъекта", "ОтборПоСвойствамПланаОбмена"):
        container = node.child(tag)
        if container is None:
            continue
        for item in container.walk():
            if tag == "ОтборПоСвойствамПланаОбмена" and item.get("ЭтоСтрокаКонстанты") is True:
                continue
            path = str(item.get("СвойствоОбъекта")).strip()
            if path:
                found.append(path)
    return found


def _plan_property_path(raw: str) -> str:
    open_at = raw.find("[")
    if open_at < 0:
        return raw
    close_at = raw.find("]", open_at + 1)
    if close_at < 0:
        return raw
    tabular = raw[open_at + 1 : close_at]
    attribute = raw[close_at + 2 :]
    if tabular and attribute:
        return f"{tabular}.{attribute.split('.', 1)[0]}"
    return attribute or tabular


def _merge_uses(target: dict[str, Any], extra: Mapping[str, Any]) -> None:
    for key, addresses in extra.get("properties", {}).items():
        bucket = target["properties"].setdefault(key, [])
        for address in addresses:
            if address not in bucket:
                bucket.append(address)


def _affected_object(
    address: str,
    side: str,
    type_name: str,
    diff: DiffIndex | None,
    old: SideReader | None,
    new: SideReader | None,
    uses: Mapping[str, Any],
    disabled: bool,
    notes: ScanNotes,
) -> dict[str, Any] | None:
    if diff is None or old is None or new is None:
        return None
    object_key = _resolve_for_scan(old, type_name, notes, side, address)
    if object_key is None:
        return None
    constant = _constant_name(type_name)
    if constant is not None:
        return _affected_constant(address, side, constant, old, new, uses, disabled)
    object_removed = object_key in diff.removed_objects
    prop_uses: dict[Any, list[str]] = uses.get("properties", {})
    disabled_uses: dict[Any, list[str]] = uses.get("disabled", {})
    value_uses: dict[str, list[str]] = uses.get("values", {})
    if object_removed:
        using = _rule_used_by(uses)
        row: dict[str, Any] = {
            "address": address,
            "side": side,
            "object": object_key,
            "object_removed": True,
            "removed": [],
            "changed": [],
            "added": [],
            "values_removed": [],
            "values_added": [],
            "removed_total": 0,
            "changed_total": 0,
            "added_total": 0,
            "values_removed_total": 0,
            "values_added_total": 0,
            "removed_used_total": 0,
            "changed_used_total": 0,
            "added_used_total": 0,
            "values_removed_used_total": 0,
            "values_added_used_total": 0,
            "used_by": using[:USED_LIMIT],
            "used_by_total": len(using),
        }
        if disabled:
            row["disabled"] = True
        return row
    old_props = old.properties(object_key)
    new_props = new.properties(object_key)
    removed_props, changed_props, added_props = _diff_property_maps(
        old_props, new_props, prop_uses, disabled_uses
    )
    removed_values = [
        {"name": name, "used_by": list(value_uses.get(name, []))}
        for name in diff.removed_values.get(object_key, [])
    ]
    added_values: list[dict[str, Any]] = [
        {"name": name} for name in diff.added_values.get(object_key, [])
    ]
    if not (removed_props or changed_props or added_props or removed_values or added_values):
        return None
    row = {
        "address": address,
        "side": side,
        "object": object_key,
        "object_removed": False,
        **_limit_list("removed", removed_props),
        **_limit_list("changed", changed_props),
        **_limit_list("added", added_props),
        **_limit_list("values_removed", removed_values),
        **_limit_list("values_added", added_values),
    }
    if disabled:
        row["disabled"] = True
    return row


def _affected_constant(
    address: str,
    side: str,
    name: str,
    old: SideReader,
    new: SideReader,
    uses: Mapping[str, Any],
    disabled: bool,
) -> dict[str, Any] | None:
    old_set = old.constants_key()
    new_set = new.constants_key()
    if old_set is None:
        return None
    old_props = old.properties(old_set)
    new_props = new.properties(new_set) if new_set else {}
    old_item = _constant_prop(old_props, name)
    new_item = _constant_prop(new_props, name)
    object_key = f"Константа.{name}"
    if old_item is None:
        return None
    if new_item is None:
        using = _rule_used_by(uses)
        row: dict[str, Any] = {
            "address": address,
            "side": side,
            "object": object_key,
            "object_removed": True,
            "removed": [],
            "changed": [],
            "added": [],
            "values_removed": [],
            "values_added": [],
            "removed_total": 0,
            "changed_total": 0,
            "added_total": 0,
            "values_removed_total": 0,
            "values_added_total": 0,
            "removed_used_total": 0,
            "changed_used_total": 0,
            "added_used_total": 0,
            "values_removed_used_total": 0,
            "values_added_used_total": 0,
            "used_by": using[:USED_LIMIT],
            "used_by_total": len(using),
        }
        if disabled:
            row["disabled"] = True
        return row
    if old_item.types == new_item.types and old_item.qualifiers == new_item.qualifiers:
        return None
    changed = [
        _changed_item(old_item, new_item, uses.get("properties", {}), uses.get("disabled", {}))
    ]
    row = {
        "address": address,
        "side": side,
        "object": object_key,
        "object_removed": False,
        **_limit_list("removed", []),
        **_limit_list("changed", changed),
        **_limit_list("added", []),
        **_limit_list("values_removed", []),
        **_limit_list("values_added", []),
    }
    if disabled:
        row["disabled"] = True
    return row


def _diff_property_maps(
    old_props: Mapping[tuple[str, str, str, str], PropSnap],
    new_props: Mapping[tuple[str, str, str, str], PropSnap],
    prop_uses: Mapping[Any, list[str]],
    disabled_uses: Mapping[Any, list[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    old_left = dict(old_props)
    new_left = dict(new_props)
    changed: list[dict[str, Any]] = []
    for key in list(old_left.keys() & new_left.keys()):
        before, after = old_left.pop(key), new_left.pop(key)
        if before.types != after.types or before.qualifiers != after.qualifiers:
            changed.append(_changed_item(before, after, prop_uses, disabled_uses))
    old_by_path: dict[tuple[str, str], list[PropSnap]] = defaultdict(list)
    new_by_path: dict[tuple[str, str], list[PropSnap]] = defaultdict(list)
    for item in old_left.values():
        old_by_path[(item.path, item.parent_kind)].append(item)
    for item in new_left.values():
        new_by_path[(item.path, item.parent_kind)].append(item)
    removed: list[dict[str, Any]] = []
    added: list[dict[str, Any]] = []
    for path_key in set(old_by_path) | set(new_by_path):
        old_items = old_by_path.get(path_key, [])
        new_items = new_by_path.get(path_key, [])
        if len(old_items) == 1 and len(new_items) == 1 and old_items[0].kind != new_items[0].kind:
            changed.append(
                _changed_item(
                    old_items[0],
                    new_items[0],
                    prop_uses,
                    disabled_uses,
                    kind_changed=True,
                )
            )
            continue
        for item in old_items:
            removed.append(_property_item(item, prop_uses, disabled_uses))
        for item in new_items:
            added.append(_property_item(item, prop_uses, disabled_uses))
    return removed, changed, added


def _changed_item(
    before: PropSnap,
    after: PropSnap,
    prop_uses: Mapping[Any, list[str]],
    disabled_uses: Mapping[Any, list[str]],
    *,
    kind_changed: bool = False,
) -> dict[str, Any]:
    item = _property_item(before, prop_uses, disabled_uses)
    old_types = set(before.types)
    new_types = set(after.types)
    added = sorted(new_types - old_types)
    removed = sorted(old_types - new_types)
    item["types_added"] = added[:TYPE_LIMIT]
    item["types_removed"] = removed[:TYPE_LIMIT]
    item["types_added_total"] = len(added)
    item["types_removed_total"] = len(removed)
    old_qual = dict(before.qualifiers)
    new_qual = dict(after.qualifiers)
    changed_keys = [
        key
        for key in sorted(set(old_qual) | set(new_qual))
        if old_qual.get(key) != new_qual.get(key)
    ]
    if changed_keys:
        item["old_qualifiers"] = {key: old_qual.get(key) for key in changed_keys}
        item["new_qualifiers"] = {key: new_qual.get(key) for key in changed_keys}
    if kind_changed or before.kind != after.kind:
        item["old_kind"] = before.kind
        item["new_kind"] = after.kind
        item["kind"] = after.kind
    return item


def _rule_used_by(uses: Mapping[str, Any]) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for bucket in (uses.get("properties", {}), uses.get("values", {})):
        for addresses in bucket.values():
            for address in addresses:
                if address not in seen:
                    seen.add(address)
                    found.append(address)
    return found


def _used_by(snap: PropSnap, prop_uses: Mapping[Any, list[str]]) -> list[str]:
    keyed = prop_uses.get((snap.path, snap.parent_kind, snap.kind))
    if keyed:
        return list(keyed)
    loose = prop_uses.get((snap.path, "", ""))
    if loose:
        return list(loose)
    path_only = prop_uses.get(snap.path)
    if path_only:
        return list(path_only)
    return []


def _property_item(
    snap: PropSnap,
    prop_uses: Mapping[Any, list[str]],
    disabled_uses: Mapping[Any, list[str]],
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "path": snap.path,
        "kind": snap.kind,
        "parent_kind": snap.parent_kind,
        "used_by": _used_by(snap, prop_uses),
    }
    disabled = _used_by(snap, disabled_uses)
    if disabled:
        item["used_by_disabled"] = disabled
    if snap.extra:
        item["extra"] = snap.extra
    return item


def _brief_item(row: dict[str, Any]) -> dict[str, Any]:
    """Неиспользуемое свойство: имена типов — только когда их мало.

    Один новый тип в «любой ссылке» меняет все субконто регистров: перечень типов у каждого
    из них занимал почти всю страницу и ничего не говорил о правилах.
    """
    brief = dict(row)
    for name in ("types_added", "types_removed"):
        if brief.get(f"{name}_total", 0) > UNUSED_TYPE_LIMIT:
            del brief[name]
    return brief


def _limit_list(name: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    used = [row for row in items if row.get("used_by")]
    unused = [row for row in items if not row.get("used_by")]
    used.sort(key=lambda row: str(row.get("path") or row.get("name") or ""))
    unused.sort(key=lambda row: str(row.get("path") or row.get("name") or ""))
    shown = used[:USED_LIMIT] + [_brief_item(row) for row in unused[:UNUSED_LIMIT]]
    return {
        name: shown,
        f"{name}_total": len(items),
        f"{name}_used_total": len(used),
    }


def find_mentions(
    document: RulesDocument,
    diffs: Mapping[str, StructureDiff | None],
    old_sides: Sides,
    new_sides: Sides,
    warnings: list[str],
    notes: ScanNotes | None = None,
) -> list[dict[str, Any]]:
    """Текстовые упоминания удалённых объектов, свойств, значений и констант."""
    scan = notes if notes is not None else ScanNotes()
    index = _mention_index(document, diffs, old_sides, new_sides, scan)
    if not any(
        index[side]["objects"]
        or index[side]["values"]
        or index[side]["constants"]
        or index[side]["properties"]
        for side in (SOURCE, TARGET)
    ):
        if notes is None:
            warnings.extend(scan.warnings())
        return []
    owners = _rule_objects(document, old_sides, scan)
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, int, str, str]] = set()
    for item in _iter_texts(document):
        cleaned = item["text"] if item["event"] == "ТипЗначения" else strip_comments(item["text"])
        for side in _text_sides(item):
            occupied: list[tuple[int, int]] = []
            _collect_full_mentions(item, cleaned, side, index[side], occupied, seen, rows)
            owner_keys = owners.get(item["owner"], {}).get(side, [])
            if not owner_keys or not _property_scope(item):
                continue
            leaves: dict[str, list[_Leaf]] = defaultdict(list)
            for object_key in owner_keys:
                headers = index[side]["headers"].get(object_key, set())
                for bucket in ("properties", "value_leaves"):
                    for leaf, shown in index[side][bucket].get(object_key, []):
                        name = leaf.casefold()
                        nested = bucket == "properties" and shown != f"{object_key}.{leaf}"
                        leaves[name].append(_Leaf(shown, nested, nested and name in headers))
            _collect_leaf_mentions(item, cleaned, side, leaves, occupied, seen, rows)
    rows.sort(
        key=lambda row: (
            0 if row["by"] == "full_name" else 1,
            row["address"],
            row["event"],
            row["line"],
            row["name"],
            row["side"],
        )
    )
    if notes is None:
        warnings.extend(scan.warnings())
    return rows


def _property_scope(item: Mapping[str, str]) -> bool:
    return item["kind"] in {"pko", "pks", "pks_group", "pvd", "pod", "pro"}


def _collect_full_mentions(
    item: Mapping[str, str],
    cleaned: str,
    side: str,
    index: Mapping[str, Any],
    occupied: list[tuple[int, int]],
    seen: set[tuple[str, str, int, str, str]],
    rows: list[dict[str, Any]],
) -> None:
    pos = 0
    while True:
        match = _PAIR.search(cleaned, pos)
        if match is None:
            break
        form = match.group(1)
        name = match.group(2)
        start = match.start()
        third = _THIRD.match(cleaned, match.end())
        if third is not None:
            value_key = (form.casefold(), name.casefold(), third.group(1).casefold())
            shown = index["values"].get(value_key)
            if shown is not None:
                _emit_mention(
                    item,
                    cleaned,
                    side,
                    start,
                    third.end(),
                    shown,
                    "full_name",
                    occupied,
                    seen,
                    rows,
                )
                pos = match.start(2)
                continue
        object_key = index["objects"].get((form.casefold(), name.casefold()))
        if object_key is None:
            object_key = index["constants"].get((form.casefold(), name.casefold()))
        if object_key is not None:
            _emit_mention(
                item,
                cleaned,
                side,
                start,
                match.end(),
                object_key,
                "full_name",
                occupied,
                seen,
                rows,
            )
        pos = match.start(2)


@dataclass(frozen=True, slots=True)
class _Leaf:
    """Удалённое свойство по последнему имени: полное имя, вложенное ли, осталось ли в шапке."""

    shown: str
    nested: bool
    in_header: bool


def _after_root(text: str, end: int) -> bool:
    """Перед позицией стоит сам объект правила: `Источник` или `Объект`, а не их реквизит."""
    match = _ROOT.search(text[max(0, end - 40) : end])
    return match is not None


def _leaf_names(leaves: Sequence[_Leaf], from_root: bool) -> str:
    """Имена, которые могло означать обращение; пусто — удалённого оно не касается.

    `Объект.Организация` читает реквизит шапки: удалённый одноимённый реквизит табличной части
    или движений тут ни при чём, если в шапке реквизит остался. Нет его в шапке — называются все.
    """
    header = [leaf for leaf in leaves if not leaf.nested]
    if from_root and header:
        leaves = header
    elif from_root and all(leaf.in_header for leaf in leaves):
        return ""
    return " или ".join(sorted({leaf.shown for leaf in leaves}))


def _collect_leaf_mentions(
    item: Mapping[str, str],
    cleaned: str,
    side: str,
    leaves: Mapping[str, Sequence[_Leaf]],
    occupied: list[tuple[int, int]],
    seen: set[tuple[str, str, int, str, str]],
    rows: list[dict[str, Any]],
) -> None:
    if not leaves:
        return
    # Имя с открывающей скобкой — вызов метода (`Товары.Количество()`), а не свойство.
    spans = [
        (*match.span(1), _after_root(cleaned, match.start()))
        for match in _LEAF.finditer(cleaned)
        if not _CALL.match(cleaned, match.end())
    ]
    spans.extend(
        (*match.span(1), _after_root(cleaned, match.start()))
        for match in _BRACKET.finditer(cleaned)
    )
    if item["event"] == "ПоследовательностьПолейПоиска":
        # Имена полей поиска стоят в строке без точки: «Наименование,ИНН» — реквизиты шапки.
        for literal in _LITERAL.finditer(cleaned):
            spans.extend(
                (*match.span(), True)
                for match in _WORD.finditer(cleaned, literal.start(), literal.end())
            )
    for start, end, from_root in sorted(set(spans)):
        found = leaves.get(cleaned[start:end].casefold())
        shown = _leaf_names(found, from_root) if found else ""
        if shown:
            _emit_mention(item, cleaned, side, start, end, shown, "name", occupied, seen, rows)


def _emit_mention(
    item: Mapping[str, str],
    cleaned: str,
    side: str,
    start: int,
    end: int,
    name: str,
    by: str,
    occupied: list[tuple[int, int]],
    seen: set[tuple[str, str, int, str, str]],
    rows: list[dict[str, Any]],
) -> None:
    overlaps = any(start < other_end and end > other_start for other_start, other_end in occupied)
    if overlaps and by == "name":
        return
    occupied.append((start, end))
    line = cleaned.count("\n", 0, start) + 1
    mark = (item["address"], item["event"], line, name, side)
    if mark in seen:
        return
    seen.add(mark)
    rows.append(
        {
            "address": item["address"],
            "event": item["event"],
            "line": line,
            "name": name,
            "side": side,
            "match": "text",
            "by": by,
            "fragment": _fragment(cleaned, start, end),
        }
    )


def _fragment(text: str, start: int, end: int) -> str:
    line_start = text.rfind("\n", 0, start) + 1
    line_end = text.find("\n", end)
    if line_end < 0:
        line_end = len(text)
    raw = text[line_start:line_end]
    stripped = raw.strip()
    if len(stripped) <= FRAGMENT_LIMIT:
        return stripped
    lead = len(raw) - len(raw.lstrip())
    rel_start = max(0, start - line_start - lead)
    rel_end = max(rel_start, end - line_start - lead)
    window = FRAGMENT_LIMIT
    left = max(0, rel_start - max(0, (window - (rel_end - rel_start)) // 2))
    piece = stripped[left : left + window]
    return piece.strip()


def _mention_index(
    document: RulesDocument,
    diffs: Mapping[str, StructureDiff | None],
    old_sides: Sides,
    new_sides: Sides,
    notes: ScanNotes,
) -> dict[str, dict[str, Any]]:
    owners = _rule_object_keys(document, old_sides, notes)
    index: dict[str, dict[str, Any]] = {}
    for side in (SOURCE, TARGET):
        objects: dict[tuple[str, str], str] = {}
        values: dict[tuple[str, str, str], str] = {}
        constants: dict[tuple[str, str], str] = {}
        properties: dict[str, list[tuple[str, str]]] = defaultdict(list)
        value_leaves: dict[str, list[tuple[str, str]]] = defaultdict(list)
        headers: dict[str, set[str]] = {}
        diff = diffs.get(side)
        old = old_sides.get(side)
        new = new_sides.get(side)
        removed_objects = set(diff.removed_objects) if diff is not None else set()
        if diff is not None:
            for key in diff.removed_objects:
                kind, _, name = key.partition(".")
                shown = key
                for form in _object_forms(kind):
                    objects[(form.casefold(), name.casefold())] = shown
            for key in diff.removed_values:
                parsed = parse_structure_key(key)
                if parsed.object_key in removed_objects:
                    continue
                kind, _, obj_name = parsed.object_key.partition(".")
                shown = f"{parsed.object_key}.{parsed.path}"
                for form in _value_forms(kind):
                    values[(form.casefold(), obj_name.casefold(), parsed.path.casefold())] = shown
                value_leaves[parsed.object_key].append((parsed.path, shown))
        if old is not None and new is not None:
            old_set = old.constants_key()
            new_set = new.constants_key()
            if old_set is not None:
                old_props = old.properties(old_set)
                new_props = new.properties(new_set) if new_set else {}
                new_names = {item.path for item in new_props.values()}
                for item in old_props.values():
                    if item.path in new_names:
                        continue
                    shown = f"Константа.{item.path}"
                    for form in _CONSTANT_FORMS:
                        constants[(form.casefold(), item.path.casefold())] = shown
            for object_key in owners.get(side, set()):
                if object_key.startswith("Константа."):
                    continue
                if object_key in removed_objects:
                    continue
                old_props = old.properties(object_key)
                new_props = new.properties(object_key)
                headers[object_key] = {
                    item.path.casefold() for item in new_props.values() if not item.parent_kind
                }
                removed, _changed, _added = _diff_property_maps(old_props, new_props, {}, {})
                for item in removed:
                    leaf = str(item["path"]).rsplit(".", 1)[-1]
                    shown = f"{object_key}.{item['path']}"
                    properties[object_key].append((leaf, shown))
        index[side] = {
            "objects": objects,
            "values": values,
            "constants": constants,
            "properties": properties,
            "value_leaves": value_leaves,
            "headers": headers,
        }
    return index


def _iter_texts(document: RulesDocument) -> Iterator[dict[str, str]]:
    if isinstance(document, RegistrationRules):
        for handler in collect_handlers(document):
            yield {
                "address": handler.address,
                "event": handler.event,
                "text": handler.text,
                "kind": "pro",
                "owner": handler.address,
            }
        return
    if not isinstance(document, ExchangeRules):
        return
    pko_addresses = sorted((rule_address(pko) for pko in document.pko()), key=len, reverse=True)
    for handler in collect_handlers(document):
        owner = handler.address
        if handler.file_prefix in {"ПКС", "ПКГС"}:
            owner = _longest_owner(handler.address, pko_addresses)
        yield {
            "address": handler.address,
            "event": handler.event,
            "text": handler.text,
            "kind": _PREFIX_KIND.get(handler.file_prefix, handler.file_prefix),
            "owner": owner,
        }
    for query in document.queries():
        text = query.values.get("Текст", "")
        if not isinstance(text, str) or not text.strip():
            continue
        yield {
            "address": rule_address(query),
            "event": "Текст",
            "text": text,
            "kind": "query",
            "owner": rule_address(query),
        }
    parameters = document.root.child("Параметры")
    if parameters is None:
        return
    for item in parameters.items:
        if item.kind.name != "parameter":
            continue
        type_name = str(item.attrs.get("ТипЗначения", "")).strip()
        if not type_name:
            continue
        yield {
            "address": rule_address(item),
            "event": "ТипЗначения",
            "text": type_name,
            "kind": "parameter",
            "owner": rule_address(item),
        }


def _longest_owner(address: str, pko_addresses: Sequence[str]) -> str:
    for candidate in pko_addresses:
        if address == candidate or address.startswith(f"{candidate} / "):
            return candidate
    return address


def _text_sides(item: Mapping[str, str]) -> tuple[str, ...]:
    kind = item["kind"]
    if kind in {"algorithm", "query", "parameter"}:
        return (SOURCE, TARGET)
    if kind == "pro":
        return (SOURCE,)
    mapped = EVENT_SIDES.get((kind, item["event"]))
    if mapped is None or mapped == "both":
        return (SOURCE, TARGET)
    if mapped == SOURCE:
        return (SOURCE,)
    return (TARGET,)


def _rule_objects(
    document: RulesDocument,
    old_sides: Sides,
    notes: ScanNotes,
) -> dict[str, dict[str, list[str]]]:
    owners: dict[str, dict[str, list[str]]] = {}
    if isinstance(document, RegistrationRules):
        nodes = document.rules()
        for node, address in zip(nodes, pro_addresses(nodes), strict=True):
            name = str(node.values.get("ОбъектМетаданныхИмя", "")).strip()
            conn = old_sides.get(SOURCE)
            key = _resolve_for_scan(conn, name, notes, SOURCE, address) if name and conn else None
            if key:
                owners[address] = {SOURCE: [key]}
        return owners
    if not isinstance(document, ExchangeRules):
        return owners
    pko_by_code, _duplicates = _pko_index(document)
    for pko in document.pko():
        address = rule_address(pko)
        sides: dict[str, list[str]] = {}
        for side, tag in ((SOURCE, _RU_SOURCE), (TARGET, _RU_TARGET)):
            name = str(pko.get(tag)).strip()
            if not name:
                continue
            conn = old_sides.get(side)
            key = _resolve_for_scan(conn, name, notes, side, address) if conn else None
            if key:
                sides[side] = [key]
        owners[address] = sides
    for pvd, _disabled in _walk_disabled(document, "ПравилаВыгрузкиДанных"):
        address = rule_address(pvd)
        names: list[str] = []
        selection = str(pvd.get("ОбъектВыборки")).strip()
        if selection:
            names.append(selection)
        code = str(pvd.get("КодПравилаКонвертации")).strip()
        pko = pko_by_code.get(rule_code(code)) if code else None
        if pko is not None:
            source_type = str(pko.get(_RU_SOURCE)).strip()
            if source_type and source_type not in names:
                names.append(source_type)
        keys: list[str] = []
        conn = old_sides.get(SOURCE)
        for name in names:
            key = _resolve_for_scan(conn, name, notes, SOURCE, address) if conn else None
            if key and key not in keys:
                keys.append(key)
        if keys:
            owners[address] = {SOURCE: keys}
    for pod, _disabled in _walk_disabled(document, "ПравилаОчисткиДанных"):
        address = rule_address(pod)
        selection = str(pod.get("ОбъектВыборки")).strip()
        conn = old_sides.get(TARGET)
        key = (
            _resolve_for_scan(conn, selection, notes, TARGET, address)
            if selection and conn
            else None
        )
        if key:
            owners[address] = {TARGET: [key]}
    return owners


def _rule_object_keys(
    document: RulesDocument,
    old_sides: Sides,
    notes: ScanNotes,
) -> dict[str, set[str]]:
    owners = _rule_objects(document, old_sides, notes)
    found: dict[str, set[str]] = {SOURCE: set(), TARGET: set()}
    for sides in owners.values():
        for side, keys in sides.items():
            found[side].update(keys)
    return found


def _object_forms(kind: str) -> list[str]:
    forms = [kind, f"{kind}Ссылка", f"{kind}Объект", f"{kind}Менеджер"]
    type_head = _KIND_TYPE_HEAD.get(kind)
    if type_head:
        forms.append(type_head)
    manager = _KIND_MANAGER.get(kind)
    if manager:
        forms.append(manager)
    if kind not in _REGISTER_KINDS and kind not in _ENUM_KINDS:
        forms.extend((f"{kind}Выборка", f"{kind}Список"))
    if kind in _REGISTER_KINDS:
        forms.extend(
            (
                f"{kind}Запись",
                f"{kind}НаборЗаписей",
                f"{kind}МенеджерЗаписи",
                f"{kind}КлючЗаписи",
            )
        )
    return sorted(set(forms), key=len, reverse=True)


def _value_forms(kind: str) -> tuple[str, ...]:
    known = _VALUE_FORMS.get(kind)
    if known:
        return known
    extra = [kind]
    manager = _KIND_MANAGER.get(kind)
    if manager:
        extra.append(manager)
    type_head = _KIND_TYPE_HEAD.get(kind)
    if type_head:
        extra.append(type_head)
    return tuple(extra)


def annotate_gone(gone: list[dict[str, Any]], affected: Sequence[Mapping[str, Any]]) -> int:
    """Помечает исчезнувшие замечания правил с удалённым объектом. Возвращает их число."""
    removed = {str(row["address"]) for row in affected if row.get("object_removed")}
    ordered = sorted(removed, key=len, reverse=True)
    count = 0
    for row in gone:
        address = str(row["address"])
        owner = _longest_owner(address, ordered) if ordered else address
        if owner in removed or address in removed:
            row["object_removed"] = True
            count += 1
        else:
            row["object_removed"] = False
    return count


def _resolve_for_scan(
    reader: SideReader | None,
    name: str,
    notes: ScanNotes,
    side: str,
    address: str,
) -> str | None:
    text = name.strip()
    if not text or reader is None:
        return None
    constant = _constant_name(text)
    if constant is not None:
        if reader.constant_exists(constant):
            return f"Константа.{constant}"
        notes.miss(side, address, text)
        return None
    found = reader.find(text)
    if found is None:
        notes.miss(side, address, text)
        return None
    return f"{found['kind']}.{found['name']}"


def _constant_name(name: str) -> str | None:
    head, dot, tail = name.strip().partition(".")
    if not dot or not tail:
        return None
    if head.casefold() in _CONSTANT_HEADS:
        return tail
    return None


def _constant_prop(
    props: Mapping[tuple[str, str, str, str], PropSnap], name: str
) -> PropSnap | None:
    for item in props.values():
        if item.path == name or item.path.casefold() == name.casefold():
            return item
    return None


def _qualifier_signature(row: sqlite3.Row, types: tuple[str, ...]) -> tuple[tuple[str, Any], ...]:
    items: list[tuple[str, Any]] = []
    for key in _QUALIFIER_INTS:
        value = int(row[key])
        if value != 0:
            items.append((key, value))
    for key in _QUALIFIER_FLAGS:
        if int(row[key]) != 0:
            items.append((key, True))
    date_parts = str(row["date_parts"])
    if date_parts and "Дата" in types:
        items.append(("date_parts", date_parts))
    return tuple(items)
