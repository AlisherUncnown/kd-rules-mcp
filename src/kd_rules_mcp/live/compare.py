"""Сверка двух выборок по ключу: разбор ответа базы и чистое сравнение (live-data-compare).

Итог `match` — только доказанное совпадение: обе выборки целиком, строки есть, ни одного
значения под вопросом. Всё, что не доказано, называется в `reasons`.
"""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from kd_rules_mcp.errors import LiveParseError, LiveStageError

_KINDS = {
    "s": "string",
    "n": "number",
    "b": "boolean",
    "d": "date",
    "i": "uuid",
    "z": "null",
    "u": "undefined",
    "x": "other",
}
_EMPTY_UUID = "00000000-0000-0000-0000-000000000000"
_EMPTY_DATE = "0001-01-01T00:00:00"
_ENUM = "Перечисление."

# Перевод имени значения перечисления источника: (тип, имя) → имена в приёмнике.
EnumMap = Mapping[tuple[str, str], frozenset[str]]
Key = tuple[tuple[str, Any], ...]


@dataclass(frozen=True, slots=True)
class Cell:
    """Значение с видом; `name` — представление ссылки, `None` — объекта в базе нет."""

    kind: str
    value: Any = None
    type: str = ""
    name: str | None = None

    @property
    def empty(self) -> bool:
        if self.kind in ("null", "undefined"):
            return True
        if self.kind in ("string", "enum"):
            return self.value == ""
        if self.kind in ("ref", "uuid"):
            return self.value == _EMPTY_UUID
        return self.kind == "date" and self.value == _EMPTY_DATE

    def view(self) -> Any:
        """Как значение видит агент: простое — само, ссылка — UUID, тип и представление."""
        if self.kind in ("null", "undefined"):
            return None
        if self.kind == "number":
            return format(self.value, "f")
        if self.kind == "boolean":
            return self.value == "true"
        if self.kind == "ref":
            return {"ref": self.value, "type": self.type, "name": self.name}
        if self.kind == "enum":
            return {"enum": self.value, "type": self.type}
        if self.kind == "other":
            return {"type": self.value}
        return self.value


@dataclass(frozen=True, slots=True)
class Side:
    """Прочитанная выборка одной базы; `rows` пусты, если строк больше предела."""

    columns: tuple[str, ...]
    count: int
    rows: tuple[tuple[Cell, ...], ...]
    read_at: str

    @property
    def complete(self) -> bool:
        return len(self.rows) == self.count


def _bad(name: str) -> LiveParseError:
    return LiveParseError(f"неверное поле ответа: {name}")


def _cell(raw: object, types: list[str], refs: dict[str, dict[str, str]]) -> Cell:
    if isinstance(raw, str) and raw and raw[0] in _KINDS:
        kind, text = _KINDS[raw[0]], raw[1:]
        if kind == "number":
            try:
                return Cell(kind, Decimal(text))
            except InvalidOperation:
                raise _bad("rows") from None
        # Код фиксированной длины дополнен пробелами: хвост в сравнении не участвует.
        return Cell(kind, text.rstrip(" ") if kind == "string" else text)
    if (
        isinstance(raw, list)
        and len(raw) == 2
        and type(raw[0]) is int
        and 0 <= raw[0] < len(types)
        and isinstance(raw[1], str)
    ):
        type_name = types[raw[0]]
        if type_name.startswith(_ENUM):
            return Cell("enum", raw[1], type_name)
        uuid = raw[1].casefold()
        return Cell("ref", uuid, type_name, refs.get(str(raw[0]), {}).get(uuid))
    raise _bad("rows")


def parse_side(payload: dict[str, Any], max_rows: int) -> Side:
    """Строгий разбор: число строк обязано сойтись, иначе «нет в приёмнике» было бы ложным."""
    columns, count, rows = payload.get("columns"), payload.get("count"), payload.get("rows")
    types, refs, read_at = payload.get("types"), payload.get("refs"), payload.get("read_at")
    if not isinstance(columns, list) or not columns or any(not isinstance(c, str) for c in columns):
        raise _bad("columns")
    if type(count) is not int or count < 0:
        raise _bad("count")
    if not isinstance(types, list) or any(not isinstance(t, str) for t in types):
        raise _bad("types")
    if not isinstance(refs, dict) or any(
        not isinstance(names, dict) or any(not isinstance(n, str) for n in names.values())
        for names in refs.values()
    ):
        raise _bad("refs")
    if not isinstance(read_at, str):
        raise _bad("read_at")
    if not isinstance(rows, list) or len(rows) != (count if count <= max_rows else 0):
        raise _bad("rows")
    found = {
        number: {uuid.casefold(): name for uuid, name in names.items()}
        for number, names in refs.items()
    }
    parsed = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(columns):
            raise _bad("rows")
        parsed.append(tuple(_cell(raw, types, found) for raw in row))
    return Side(tuple(columns), count, tuple(parsed), read_at)


def compare_cells(source: Cell, target: Cell, enums: EnumMap) -> tuple[str, str] | None:
    """`None` — равны, иначе («different» или «uncertain», вид расхождения)."""
    if "other" in (source.kind, target.kind):
        return "uncertain", "not_comparable"
    names = enums.get((source.type, source.value)) if source.kind == "enum" else None
    if names is not None and not source.empty and (target.empty or target.kind == "enum"):
        # Пустой перевод ПКЗ — тоже правило: значение источника в приёмнике не заполняется.
        translated = "" if target.empty else target.value
        if translated in names:
            return None if len(names) == 1 else ("uncertain", "ambiguous_rule")
        return "different", "target_empty" if target.empty else "value"
    if source.empty and target.empty:
        return None
    if source.empty:
        return "different", "source_empty"
    if target.empty:
        return "different", "target_empty"
    if source.kind != target.kind:
        return "different", "type"
    if source.kind == "ref":
        if source.name is None and target.name is None and source.value != target.value:
            return "different", "value"
        # Битая ссылка — расхождение и при совпавшем UUID: объект в приёмник не пришёл.
        if target.name is None:
            # Битая уже в источнике — обмен ничего не потерял, но и равенство не доказано.
            return (
                ("uncertain", "missing_both")
                if source.name is None
                else ("different", "target_missing")
            )
        if source.value == target.value:
            return None
        if source.name is not None and source.name.strip() == target.name.strip():
            return "uncertain", "same_name"
        return "different", "value"
    if source.value == target.value:
        return None
    if source.kind == "string" and source.value.startswith(target.value):
        return "different", "truncated"
    return "different", "value"


def _column_index(side: Side, title: str) -> dict[str, int]:
    index = {name.casefold(): position for position, name in enumerate(side.columns)}
    if len(index) != len(side.columns):
        raise LiveStageError(f"повтор колонки в запросе {title}")
    return index


def _choose(
    source: dict[str, int],
    target: dict[str, int],
    key: list[str],
    fields: list[str] | None,
    names: Iterable[str],
) -> list[str]:
    """Сверяемые колонки. Без `fields` колонка одной стороны — ошибка, а не пропуск (Р8)."""
    for name in [*key, *(fields or [])]:
        lost = [
            title
            for title, index in (("источника", source), ("приёмника", target))
            if name.casefold() not in index
        ]
        if lost:
            raise LiveStageError(f"нет колонки «{name}» в запросе {' и '.join(lost)}")
    if fields is not None:
        return fields
    single = sorted(source.keys() ^ target.keys())
    if single:
        raise LiveStageError(
            f"колонки только в одном запросе: {', '.join(single)}; "
            "дайте одинаковые псевдонимы или перечислите fields"
        )
    keys = {name.casefold() for name in key}
    return [name for name in names if name.casefold() not in keys]


def _keyed(
    side: Side, positions: list[int], enums: EnumMap
) -> tuple[dict[Key, list[tuple[Cell, ...]]], int]:
    """Строки по ключу и число строк, у которых ключ пуст целиком."""
    grouped: dict[Key, list[tuple[Cell, ...]]] = {}
    empty = 0
    for row in side.rows:
        cells = [row[position] for position in positions]
        if all(cell.empty for cell in cells):
            empty += 1
            continue
        key = tuple(_key_part(cell, enums) for cell in cells)
        if all(kind == "empty" for kind, _ in key):  # ПКЗ переводит значение в пустое
            empty += 1
            continue
        grouped.setdefault(key, []).append(row)
    return grouped, empty


def _key_part(cell: Cell, enums: EnumMap) -> tuple[str, Any]:
    if cell.empty:
        return "empty", ""
    if cell.kind == "enum":
        names = enums.get((cell.type, cell.value), frozenset({cell.value}))
        if len(names) > 1:
            raise LiveStageError(
                f"значение ключа «{cell.value}» ({cell.type}) переводится правилами неоднозначно: "
                f"{', '.join(sorted(names))}; выберите другой ключ"
            )
        name = next(iter(names))
        return ("enum", name) if name else ("empty", "")
    return cell.kind, cell.value


def _check_key_kinds(source: Side, target: Side, key: list[str], places: list[list[int]]) -> None:
    for name, left, right in zip(key, *places, strict=True):
        kinds = [
            {row[position].kind for row in side.rows if not row[position].empty}
            for side, position in ((source, left), (target, right))
        ]
        if any("other" in found for found in kinds):
            raise LiveStageError(f"колонка ключа «{name}»: значения такого типа не сверяются")
        if all(kinds) and not kinds[0] & kinds[1]:
            raise LiveStageError(
                f"колонка ключа «{name}» разного типа: "
                f"{', '.join(sorted(kinds[0]))} и {', '.join(sorted(kinds[1]))}"
            )


@dataclass(slots=True)
class Comparison:
    """Полный результат; сокращает его для ответа сервис."""

    verdict: str
    reasons: list[str]
    key: list[str]
    fields: list[str]
    counts: dict[str, int] = field(default_factory=dict)
    by_field: dict[str, dict[str, int]] = field(default_factory=dict)
    other_types: dict[str, list[str]] = field(default_factory=dict)
    only_source: list[dict[str, Any]] = field(default_factory=list)
    only_target: list[dict[str, Any]] = field(default_factory=list)
    duplicates: list[dict[str, Any]] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)


def compare_sides(
    source: Side,
    target: Side,
    key: list[str],
    fields: list[str] | None = None,
    enums: EnumMap | None = None,
    doubts: Iterable[str] = (),
) -> Comparison:
    """`doubts` — причины, по которым совпадение нельзя считать доказанным (часть выборки)."""
    enums = enums or {}
    left, right = _column_index(source, "источника"), _column_index(target, "приёмника")
    chosen = _choose(left, right, key, fields, source.columns)
    large = [
        f"{title}: {side.count} строк, больше предела; сузьте отбор или увеличьте max_rows"
        for title, side in (("источник", source), ("приёмник", target))
        if not side.complete
    ]
    if large:
        return Comparison("incomplete", large, key, chosen)
    if not source.rows and not target.rows:
        return Comparison("empty", ["обе выборки пусты: сверять нечего"], key, chosen)
    places = [[index[name.casefold()] for name in key] for index in (left, right)]
    _check_key_kinds(source, target, key, places)
    # Имя перечисления источника в ключе переводится по правилам, у приёмника — уже своё.
    source_rows, source_empty = _keyed(source, places[0], enums)
    target_rows, target_empty = _keyed(target, places[1], {})
    result = Comparison("match", list(doubts), key, chosen)

    def key_view(row: tuple[Cell, ...], positions: list[int]) -> dict[str, Any]:
        return {name: row[p].view() for name, p in zip(key, positions, strict=True)}

    result.only_source = [
        key_view(rows[0], places[0]) for k, rows in source_rows.items() if k not in target_rows
    ]
    result.only_target = [
        key_view(rows[0], places[1]) for k, rows in target_rows.items() if k not in source_rows
    ]
    compared = equal = 0
    totals: Counter[str] = Counter()
    types: dict[str, set[str]] = {}
    for k in dict.fromkeys([*source_rows, *target_rows]):
        pair = source_rows.get(k, []), target_rows.get(k, [])
        if max(map(len, pair)) > 1:
            shown = (pair[0], places[0]) if pair[0] else (pair[1], places[1])
            result.duplicates.append(
                {"key": key_view(shown[0][0], shown[1]), "source": len(pair[0])}
                | {"target": len(pair[1])}
            )
            continue
        if not all(pair):
            continue
        compared += 1
        found: dict[str, Any] = {}
        # Ключ совпал, но его ссылка может быть битой: сверяется вместе с полями.
        for name in [*key, *chosen]:
            a = pair[0][0][left[name.casefold()]]
            b = pair[1][0][right[name.casefold()]]
            if a.type and b.type and a.type != b.type:
                types.setdefault(name, set()).add(f"{a.type} → {b.type}")
            outcome = compare_cells(a, b, enums)
            if outcome is None:
                continue
            status, reason = outcome
            totals[status] += 1
            result.by_field.setdefault(name, {"different": 0, "uncertain": 0})[status] += 1
            found[name] = {
                "status": status,
                "reason": reason,
                "source": a.view(),
                "target": b.view(),
            }
        if found:
            result.rows.append({"key": key_view(pair[0][0], places[0]), "fields": found})
        else:
            equal += 1
    result.other_types = {name: sorted(pairs) for name, pairs in types.items()}
    result.counts = {
        "source_rows": source.count,
        "target_rows": target.count,
        "compared": compared,
        "equal": equal,
        "only_source": len(result.only_source),
        "only_target": len(result.only_target),
        "duplicate_keys": len(result.duplicates),
        "empty_key_source": source_empty,
        "empty_key_target": target_empty,
        "different_values": totals["different"],
        "uncertain_values": totals["uncertain"],
    }
    if totals["uncertain"]:
        result.reasons.append("есть значения под вопросом: см. rows со status=uncertain")
    if source_empty or target_empty:
        result.reasons.append("есть строки с пустым ключом: они не сверялись")
    if result.only_source or result.only_target or result.duplicates or totals["different"]:
        result.verdict = "differences"
    elif result.reasons:
        result.verdict = "uncertain"
    return result
