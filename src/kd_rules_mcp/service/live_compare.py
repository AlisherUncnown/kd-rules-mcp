"""`live_data_compare`: то ли пришло в приёмник — сверка двух выборок песочниц по ключу."""

from __future__ import annotations

import json
from itertools import pairwise
from typing import TYPE_CHECKING, Any, cast

from kd_rules_mcp.kd2.queries import tokens
from kd_rules_mcp.live.codegen.compare import rows_code
from kd_rules_mcp.live.compare import Comparison, EnumMap, Side, compare_sides, parse_side
from kd_rules_mcp.live.compare_rules import PkoQueries, enum_map, pko_queries
from kd_rules_mcp.live.runs import execute
from kd_rules_mcp.service.base import ServiceBase

if TYPE_CHECKING:
    from kd_rules_mcp.service.live import LiveMixin

MAX_ROWS = 20_000
_SHOWN_TEXT = 200
_SECTIONS = ("only_source", "only_target", "duplicates", "rows")


def _query_params(text: str) -> set[str]:
    """Имена параметров `&Имя` вне строк и комментариев запроса, без учёта регистра."""
    items = tokens(text)
    return {
        after.value.casefold()
        for before, after in pairwise(items)
        if before.value == "&" and not before.string and before.end == after.start
    }


def _is_partial(text: str) -> bool:
    """`ПЕРВЫЕ` в любом месте запроса: выборка может быть частью целого.

    Подзапрос тоже урезает её (`ИЗ (ВЫБРАТЬ ПЕРВЫЕ …)`, `В (ВЫБРАТЬ ПЕРВЫЕ …)`), а отличить
    безобидный без разбора запроса нельзя — агент видит причину и решает сам.
    """
    return any(
        not item.string and item.value.casefold() in ("первые", "top") for item in tokens(text)
    )


def _clip(value: Any) -> Any:
    """Длинные строки в ответе обрезаются; целиком они в отчёте прогона."""
    if isinstance(value, str) and len(value) > _SHOWN_TEXT:
        return value[:_SHOWN_TEXT] + "…"
    if isinstance(value, dict):
        return {name: _clip(item) for name, item in value.items()}
    return value


def _names(value: list[str] | None, title: str) -> list[str] | None:
    if value is None:
        return None
    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError(f"{title}: нужен список имён колонок")
    names = [v.strip() for v in value]
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError(f"{title}: имена повторяются")
    return names


class LiveCompareMixin(ServiceBase):
    """Только чтение двух песочниц; записи через контекст агента не проходят."""

    def live_data_compare(
        self,
        source: str,
        target: str,
        source_query: str | None = None,
        target_query: str | None = None,
        key: list[str] | None = None,
        fields: list[str] | None = None,
        params: dict[str, Any] | None = None,
        rules_id: str | None = None,
        pko: str | None = None,
        source_where: str | None = None,
        target_where: str | None = None,
        max_rows: int = 5000,
        limit: int = 20,
    ) -> dict[str, Any]:
        if type(max_rows) is not int or not 1 <= max_rows <= MAX_ROWS:
            raise ValueError(f"max_rows: 1…{MAX_ROWS}")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("limit: 1…200")
        chosen_key, chosen_fields = _names(key, "key"), _names(fields, "fields")
        by_rules = rules_id is not None or pko is not None
        if by_rules and (source_query or target_query):
            raise ValueError("нужны либо запросы, либо rules_id и pko")
        with self._lock:
            built: PkoQueries | None = None
            enums: EnumMap = {}
            if by_rules:
                if not rules_id or not pko:
                    raise ValueError("rules_id и pko задаются вместе")
                rules = self._exchange(rules_id)
                built = pko_queries(rules, pko, source_where, target_where, chosen_key)
                enums = enum_map(rules)
                queries = (built.source, built.target)
                chosen_key = built.key
            else:
                if source_where or target_where:
                    raise ValueError("source_where и target_where — только с rules_id и pko")
                if not (source_query or "").strip() or not (target_query or "").strip():
                    raise ValueError("нужны source_query и target_query или rules_id и pko")
                queries = (str(source_query), str(target_query))
            if not chosen_key:
                raise ValueError("нужен key: одна или несколько колонок обоих запросов")
            if chosen_fields is not None:
                keys = {name.casefold() for name in chosen_key}
                chosen_fields = [name for name in chosen_fields if name.casefold() not in keys]
            codes = self._compare_codes(queries, params or {}, max_rows)
            doubts = [
                f"{title}: в запросе есть ПЕРВЫЕ — выбраны, возможно, не все строки"
                for title, query in zip(("источник", "приёмник"), queries, strict=True)
                if _is_partial(query)
            ]
            live = cast("LiveMixin", self)
            accesses = live._live_pair(source, target)
            run = live._live_run("live_data_compare")
            sides: list[Side] = []
            for label, access, code in zip(("ИСТОЧНИК", "ПРИЕМНИК"), accesses, codes, strict=True):

                def read(a=access, c=code) -> bool:
                    sides.append(parse_side(execute(a, c), max_rows))
                    return True

                run.stage(label, read)
            result = run.stage(
                "СВЕРКА",
                lambda: compare_sides(sides[0], sides[1], chosen_key, chosen_fields, enums, doubts),
            )
            if not isinstance(result, Comparison):
                return run.result()
            extra: dict[str, Any] = {}
            if built is not None:
                # Ключ из свойств поиска — уже сверенные свойства; одна ссылка — нет.
                bare = built.skipped or [name.casefold() for name in result.key] == ["ссылка"]
                if (
                    result.verdict == "match"
                    and not result.fields
                    and chosen_fields is None
                    and bare
                ):
                    result.verdict = "uncertain"
                    result.reasons.append("по правилу сверен только ключ, свойства не сверялись")
                extra = {
                    "queries": {"source": built.source, "target": built.target},
                    "skipped": built.skipped,
                    "notes": built.notes,
                }
            view = {
                "verdict": result.verdict,
                "reasons": result.reasons,
                "source": {"base": source, "rows": sides[0].count, "read_at": sides[0].read_at},
                "target": {"base": target, "rows": sides[1].count, "read_at": sides[1].read_at},
                "key": result.key,
                "fields": result.fields,
                "counts": result.counts,
                "by_field": result.by_field,
                "other_types": result.other_types,
                **extra,
            }
            sections = {name: getattr(result, name) for name in _SECTIONS}
            report = run.path / "compare.json"
            report.write_text(
                json.dumps({**view, **sections}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
                newline="\n",
            )
            return run.result(
                report_path=self._host(report),
                **view,
                **{
                    name: {
                        "items": [_clip(item) for item in items[:limit]],
                        "total": len(items),
                        "has_more": len(items) > limit,
                    }
                    for name, items in sections.items()
                },
            )

    @staticmethod
    def _compare_codes(
        queries: tuple[str, str], params: dict[str, Any], max_rows: int
    ) -> tuple[str, str]:
        """Каждому запросу — только его параметры; лишний и недостающий — отказ до сети."""
        given = {name.casefold(): (name, value) for name, value in params.items()}
        if len(given) != len(params):
            raise ValueError("params: имена повторяются")
        used = [_query_params(query) for query in queries]
        missing = sorted((used[0] | used[1]) - given.keys())
        if missing:
            raise ValueError(f"нет значений параметров запроса: {', '.join(missing)}")
        spare = sorted(
            name for folded, (name, _) in given.items() if folded not in used[0] | used[1]
        )
        if spare:
            raise ValueError(f"параметров нет ни в одном запросе: {', '.join(spare)}")
        source, target = (
            rows_code(query, dict(given[name] for name in sorted(names)), max_rows)
            for query, names in zip(queries, used, strict=True)
        )
        return source, target
