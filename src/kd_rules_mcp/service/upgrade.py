"""Диагностика правил после обновления конфигурации: только чтение."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, cast

from kd_rules_mcp.kd2.model import RegistrationRules
from kd_rules_mcp.service.base import ServiceBase
from kd_rules_mcp.service.checks import validation_report
from kd_rules_mcp.service.rules import RulesMixin
from kd_rules_mcp.service.views import parse_level, slice_rows
from kd_rules_mcp.structures.queries import StructureDiff, compare_structures
from kd_rules_mcp.validation.report import Level
from kd_rules_mcp.validation.upgrade import (
    SOURCE,
    TARGET,
    ScanNotes,
    SideReader,
    affected_rules,
    annotate_gone,
    diff_reports,
    find_mentions,
    row_is_affected_used,
    skipped_both_only,
    skipped_only,
)

_SECTIONS = ("new", "changed", "gone", "affected", "mentions")
_LEVEL_SECTIONS = frozenset({"new", "changed", "gone"})
_BOUNDARY = (
    "Не проверялись вычисленные имена, реквизиты в общих алгоритмах, поля запросов "
    "без псевдонима, строки имён свойств вне полей поиска и типы приёмника в "
    "обработчиках выгрузки; упоминания — текстовое совпадение."
)


class UpgradeMixin(ServiceBase):
    """rules_upgrade_check: разница проверок на прежних и новых структурах."""

    def rules_upgrade_check(
        self,
        project_id: str,
        new_source_structure: str | None = None,
        new_target_structure: str | None = None,
        source_structure: str | None = None,
        target_structure: str | None = None,
        exchange_project_id: str | None = None,
        section: str = "new",
        level: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        selected = parse_level(level)
        section_name = _parse_section(section)
        if selected and section_name not in _LEVEL_SECTIONS:
            raise ValueError(
                f"Параметр level отбирает только разделы new, changed и gone, не «{section_name}»"
            )
        with self._lock:
            document = self._document(project_id)
            project = self.workspace.get(project_id)
            if isinstance(document, RegistrationRules) and (
                new_target_structure is not None or target_structure is not None
            ):
                name = (
                    "new_target_structure"
                    if new_target_structure is not None
                    else "target_structure"
                )
                raise ValueError(
                    f"Параметр {name} не используется: правила регистрации проверяются "
                    "по структуре источника"
                )
            old_source, old_target, exchange_id = self._old_inputs(
                project, source_structure, target_structure, exchange_project_id
            )
            _refuse_new_sides(old_source, old_target, new_source_structure, new_target_structure)
            new_source = new_source_structure or old_source
            new_target = new_target_structure or old_target
            with self._upgrade_sides(old_source, old_target, new_source, new_target) as sides:
                old_src, old_tgt, new_src, new_tgt = sides
                paired = self._paired(document, exchange_id, project.source_path)
                old_report = validation_report(
                    document, old_src, old_tgt, project.source_path, paired
                )
                new_report = validation_report(
                    document, new_src, new_tgt, project.source_path, paired
                )
                diffs = {
                    SOURCE: _side_diff(old_src, new_src),
                    TARGET: _side_diff(old_tgt, new_tgt),
                }
                warnings: list[str] = []
                warnings.extend(
                    _comparability_warnings(self.store.meta, old_source, new_source, SOURCE)
                )
                warnings.extend(
                    _comparability_warnings(self.store.meta, old_target, new_target, TARGET)
                )
                notes = ScanNotes()
                old_readers = {SOURCE: _reader(old_src), TARGET: _reader(old_tgt)}
                new_readers = {SOURCE: _reader(new_src), TARGET: _reader(new_tgt)}
                if old_src is None or new_src is None:
                    notes.missing_sides.append(SOURCE)
                if not isinstance(document, RegistrationRules) and (
                    old_tgt is None or new_tgt is None
                ):
                    notes.missing_sides.append(TARGET)
                issue_diff = diff_reports(old_report, new_report)
                affected = affected_rules(
                    document,
                    diffs,
                    old_readers,
                    new_readers,
                    warnings,
                    notes,
                )
                mentions = find_mentions(
                    document,
                    diffs,
                    old_readers,
                    new_readers,
                    warnings,
                    notes,
                )
                warnings.extend(notes.warnings())
                gone_removed = annotate_gone(issue_diff.gone, affected)
                structures = {
                    SOURCE: {
                        "old": _structure_info(self.store.meta, old_source),
                        "new": _structure_info(self.store.meta, new_source),
                    },
                    TARGET: {
                        "old": _structure_info(self.store.meta, old_target),
                        "new": _structure_info(self.store.meta, new_target),
                    },
                }
        counts = {
            "new": len(issue_diff.new),
            "changed": len(issue_diff.changed),
            "gone": len(issue_diff.gone),
            "same": len(issue_diff.same),
            "affected": len(affected),
            "affected_used": sum(1 for row in affected if row_is_affected_used(row)),
            "mentions": len(mentions),
            "gone_object_removed": gone_removed,
            "structure": {
                SOURCE: _diff_counts(diffs[SOURCE]),
                TARGET: _diff_counts(diffs[TARGET]),
            },
        }
        rows = _section_rows(section_name, issue_diff, affected, mentions, selected)
        page = slice_rows(rows, offset, limit)
        return {
            "structures": structures,
            "counts": counts,
            "summary": _summary(counts, issue_diff.skipped, gone_removed),
            "warnings": warnings,
            "skipped": issue_diff.skipped,
            "section": section_name,
            "items": page["items"],
            "total": page["total"],
            "offset": page["offset"],
            "limit": page["limit"],
            "has_more": page["has_more"],
        }

    def _old_inputs(
        self,
        project: Any,
        source_structure: str | None,
        target_structure: str | None,
        exchange_project_id: str | None,
    ) -> tuple[str | None, str | None, str | None]:
        source, target, exchange, dropped = RulesMixin._validation_inputs(
            cast(RulesMixin, self),
            project,
            source_structure,
            target_structure,
            exchange_project_id,
        )
        if dropped:
            names = ", ".join(dropped)
            raise ValueError(f"Запомненная структура отброшена: {names}")
        return source, target, exchange

    @contextmanager
    def _upgrade_sides(
        self,
        old_source: str | None,
        old_target: str | None,
        new_source: str | None,
        new_target: str | None,
    ) -> Iterator[
        tuple[
            sqlite3.Connection | None,
            sqlite3.Connection | None,
            sqlite3.Connection | None,
            sqlite3.Connection | None,
        ]
    ]:
        opened: dict[str, sqlite3.Connection] = {}
        try:
            yield (
                self._cached_side(old_source, opened),
                self._cached_side(old_target, opened),
                self._cached_side(new_source, opened),
                self._cached_side(new_target, opened),
            )
        finally:
            for conn in opened.values():
                conn.close()

    def _cached_side(
        self, structure_id: str | None, opened: dict[str, sqlite3.Connection]
    ) -> sqlite3.Connection | None:
        if not structure_id:
            return None
        found = opened.get(structure_id)
        if found is not None:
            return found
        self._require_structure(structure_id)
        conn = self.store.open(structure_id)
        opened[structure_id] = conn
        return conn


def _reader(conn: sqlite3.Connection | None) -> SideReader | None:
    return None if conn is None else SideReader(conn)


def _parse_section(section: str) -> str:
    if section in _SECTIONS:
        return section
    allowed = ", ".join(_SECTIONS)
    raise ValueError(f"Недопустимый section «{section}»; допустимы: {allowed}")


def _refuse_new_sides(
    old_source: str | None,
    old_target: str | None,
    new_source: str | None,
    new_target: str | None,
) -> None:
    if not new_source and not new_target:
        raise ValueError(
            "Не передана ни одна новая структура: new_source_structure или new_target_structure"
        )
    if new_source:
        if not old_source:
            raise ValueError("Прежняя структура стороны источника неизвестна: source_structure")
        if new_source == old_source:
            raise ValueError("Новая структура совпадает с прежней: new_source_structure")
    if new_target:
        if not old_target:
            raise ValueError("Прежняя структура стороны приёмника неизвестна: target_structure")
        if new_target == old_target:
            raise ValueError("Новая структура совпадает с прежней: new_target_structure")


def _side_diff(
    old: sqlite3.Connection | None, new: sqlite3.Connection | None
) -> StructureDiff | None:
    if old is None or new is None:
        return None
    return compare_structures(old, new)


def _diff_counts(diff: StructureDiff | None) -> dict[str, int] | None:
    return None if diff is None else diff.counts()


def _structure_info(meta_of: Any, structure_id: str | None) -> dict[str, str] | None:
    if not structure_id:
        return None
    meta = meta_of(structure_id)
    return {
        "id": structure_id,
        "config_name": meta.get("config_name", ""),
        "config_version": meta.get("config_version", ""),
    }


def _comparability_warnings(
    meta_of: Any, old_id: str | None, new_id: str | None, side: str
) -> list[str]:
    if not old_id or not new_id or old_id == new_id:
        return []
    old_meta = meta_of(old_id)
    new_meta = meta_of(new_id)
    title = "источника" if side == SOURCE else "приёмника"
    warnings: list[str] = []
    old_name = (old_meta.get("config_name") or "").strip()
    new_name = (new_meta.get("config_name") or "").strip()
    if not old_name or not new_name:
        warnings.append(f"Имя конфигурации {title} не сверено: поле пустое или отсутствует")
    elif old_name != new_name:
        warnings.append(f"Разные имена конфигураций {title}: «{old_name}» и «{new_name}»")
    old_version = (old_meta.get("config_version") or "").strip()
    new_version = (new_meta.get("config_version") or "").strip()
    if not old_version or not new_version:
        warnings.append(f"Версия конфигурации {title} не сверена: поле пустое или отсутствует")
    elif old_version == new_version:
        warnings.append(
            f"Одинаковые версии конфигурации {title} ({old_version}): "
            "возможно, передана та же выгрузка"
        )
    old_source = (old_meta.get("source") or "").strip()
    new_source = (new_meta.get("source") or "").strip()
    md83 = "md83exp" in {old_source, new_source}
    if not old_source or not new_source:
        warnings.append(f"Способ загрузки структуры {title} не сверен: поле пустое или отсутствует")
    elif old_source != new_source:
        warnings.append(f"Разный способ загрузки структуры {title}: {old_source} и {new_source}")
    if md83:
        warnings.append(f"Структура {title} из MD83Exp: состав расширений не сверяется")
        return warnings
    old_ext = _extensions(old_meta.get("extensions"))
    new_ext = _extensions(new_meta.get("extensions"))
    if old_ext is None or new_ext is None:
        warnings.append(f"Набор расширений {title} не сверен: поле пустое или отсутствует")
        return warnings
    missing = sorted(old_ext - new_ext)
    extra = sorted(new_ext - old_ext)
    if missing or extra:
        parts: list[str] = []
        if missing:
            parts.append("нет " + ", ".join(missing))
        if extra:
            parts.append("лишние " + ", ".join(extra))
        warnings.append(f"Разный набор расширений {title}: {'; '.join(parts)}")
    return warnings


def _extensions(raw: str | None) -> set[str] | None:
    if raw is None or raw == "":
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, list):
        return None
    return {str(item) for item in parsed}


def _without_empty(row: dict[str, Any]) -> dict[str, Any]:
    """Строка без пустых списков и нулевых чисел: нет поля — нет и изменений этого вида."""
    return {
        name: value
        for name, value in row.items()
        if value or name in {"address", "side", "object", "object_removed"}
    }


def _section_rows(
    section: str,
    issue_diff: Any,
    affected: list[dict[str, Any]],
    mentions: list[dict[str, Any]],
    level: str | None,
) -> list[dict[str, Any]]:
    if section == "affected":
        return [_without_empty(row) for row in affected]
    if section == "mentions":
        return mentions
    if section == "changed":
        rows = list(issue_diff.changed)
        if level:
            wanted = Level(level).value
            rows = [row for row in rows if row["new_level"] == wanted]
        return rows
    rows = list(issue_diff.new if section == "new" else issue_diff.gone)
    if level:
        wanted = Level(level).value
        rows = [row for row in rows if row["level"] == wanted]
    return rows


def _summary(counts: dict[str, Any], skipped: list[dict[str, str]], gone_removed: int = 0) -> str:
    parts = [
        f"Новых замечаний: {counts['new']}",
        f"изменившихся: {counts['changed']}",
        f"исчезнувших: {counts['gone']}",
        f"прежних: {counts['same']}",
        f"затронутых правил: {counts['affected']}",
        f"из них с удалением или используемым изменением: {counts.get('affected_used', 0)}",
        f"упоминаний: {counts['mentions']}",
    ]
    text = ", ".join(parts) + "."
    if gone_removed:
        text += (
            f" Исчезнувших замечаний у правил с удалённым объектом: {gone_removed}"
            " — это не доказывает исправления."
        )
    old_only = skipped_only(skipped, "old")
    new_only = skipped_only(skipped, "new")
    both = skipped_both_only(skipped)
    if old_only:
        text += (
            " Проверки не выполнялись на прежней структуре: "
            + ", ".join(old_only)
            + " — их замечания в новых могли быть и до обновления."
        )
    if new_only:
        text += (
            " Проверки не выполнялись на новой структуре: "
            + ", ".join(new_only)
            + " — исчезнувшие замечания этих проверок не доказывают исправления."
        )
    if both:
        text += " Не выполнены в обоих прогонах: " + ", ".join(both) + "."
    return text + " " + _BOUNDARY
