"""Что из модуля исполнится на сервере: директивы расширений и ветки `#Если`.

Каждая функция возвращает текст той же длины с теми же переводами строк: убранное заменено
пробелами, номера строк прежние. Директива занимает начало строки, поэтому директивы разбираются до
литералов: правка расширения может менять строку, которая литерал закрывает.

Условие с именами, которых здесь нет (`Windows`), со скобками или без `Тогда` не вычисляется: ветка
остаётся в тексте и попадает в `unclear`, а важна ли она, решает вызывающий.
"""

import re
from dataclasses import dataclass

from kd_rules_mcp.kd2.bsl_text import blank

_DIRECTIVE = re.compile(r"^[ \t]*#[ \t]*(\w+)([^\n]*)", re.MULTILINE)
_CONDITION = re.compile(r"\s*(.*?)\s*\b(?:Тогда|Then)\s*", re.IGNORECASE)
_OR = re.compile(r"\b(?:Или|Or)\b", re.IGNORECASE)
_AND = re.compile(r"\b(?:И|And)\b", re.IGNORECASE)
_NAME = re.compile(r"\s*((?:(?:Не|Not)\s+)*)(\w+)\s*", re.IGNORECASE)

_DELETE = frozenset({"удаление", "delete"})
_END_DELETE = frozenset({"конецудаления", "enddelete"})
_INSERT = frozenset({"вставка", "конецвставки", "insert", "endinsert"})
_IF = frozenset({"если", "if"})
_ELSE_IF = frozenset({"иначеесли", "elsif"})
_ELSE = frozenset({"иначе", "else"})
_END_IF = frozenset({"конецесли", "endif"})

_SERVER = frozenset({"сервер", "server", "насервере", "atserver"})
_NOT_SERVER = frozenset(
    {"клиент", "client", "наклиенте", "atclient", "тонкийклиент", "thinclient"}
    | {"вебклиент", "webclient", "мобильныйклиент", "mobileclient"}
    | {"толстыйклиентобычноеприложение", "thickclientordinaryapplication"}
    | {"толстыйклиентуправляемоеприложение", "thickclientmanagedapplication"}
    | {"внешнеесоединение", "externalconnection"}
    | {"мобильноеприложениеклиент", "mobileappclient"}
    | {"мобильноеприложениесервер", "mobileappserver"}
    | {"мобильныйавтономныйсервер", "mobilestandaloneserver"}
)


@dataclass(frozen=True, slots=True)
class ServerText:
    """`text` — без веток, которые на сервере не исполняются, и без строк директив.

    `unclear` — интервалы веток, про которые это неизвестно: в `text` они оставлены.
    """

    text: str
    unclear: tuple[tuple[int, int], ...]

    def is_unclear(self, start: int, end: int) -> bool:
        return any(left < end and start < right for left, right in self.unclear)

    @property
    def sure(self) -> str:
        """`text` без неясных веток: только то, что исполнится точно."""
        return blank(self.text, list(self.unclear))


def apply_edits(text: str) -> str:
    """Текст метода `&ИзменениеИКонтроль` после правки: без `#Удаление`, вставки на месте."""
    spans: list[tuple[int, int]] = []
    deleted: int | None = None
    for found in _DIRECTIVE.finditer(text):
        word = found[1].casefold()
        if deleted is not None:
            if word in _END_DELETE:
                spans.append((deleted, found.end()))
                deleted = None
        elif word in _DELETE:
            deleted = found.start()
        elif word in _INSERT or word in _END_DELETE:
            spans.append(found.span())
    if deleted is not None:
        spans.append((deleted, len(text)))
    return blank(text, spans)


def broken_directive(text: str) -> str:
    """Первая директива без пары (`#Если` без `#КонецЕсли`): файл оборван или испорчен."""
    opened: list[str] = []
    deleted = ""
    for found in _DIRECTIVE.finditer(text):
        word = found[1].casefold()
        if deleted:
            deleted = "" if word in _END_DELETE else deleted
        elif word in _DELETE:
            deleted = f"#{found[1]}"
        elif word in _IF:
            opened.append(f"#{found[1]}")
        elif word in _END_DELETE or (word in _ELSE_IF | _ELSE | _END_IF and not opened):
            return f"#{found[1]}"
        elif word in _END_IF:
            opened.pop()
    return deleted or (opened[-1] if opened else "")


def server_text(text: str) -> ServerText:
    """Ветки препроцессора, которые исполняет сервер."""
    removed: list[tuple[int, int]] = []
    unclear: list[tuple[int, int]] = []
    # Для каждого открытого `#Если`: исполняется ли охватывающий код и что решили прежние ветки.
    stack: list[tuple[bool | None, bool | None]] = []
    current: bool | None = True
    position = 0
    for found in _DIRECTIVE.finditer(text):
        word = found[1].casefold()
        if current is not True:
            (unclear if current is None else removed).append((position, found.start()))
        removed.append(found.span())
        position = found.end()
        if word in _IF:
            value = _condition(found[2])
            stack.append((current, value))
            current = _both(current, value)
        elif word in _ELSE_IF and stack:
            parent, taken = stack[-1]
            value = _condition(found[2])
            stack[-1] = (parent, _either(taken, value))
            current = _both(parent, _both(_negate(taken), value))
        elif word in _ELSE and stack:
            parent, taken = stack[-1]
            current = _both(parent, _negate(taken))
        elif word in _END_IF and stack:
            current = stack.pop()[0]
    if current is not True:
        (unclear if current is None else removed).append((position, len(text)))
    return ServerText(blank(text, removed), tuple(unclear))


def _condition(text: str) -> bool | None:
    """Условие на сервере; `None` — не вычисляется."""
    found = _CONDITION.fullmatch(text.partition("//")[0])
    if found is None:
        return None
    result: bool | None = False
    for part in _OR.split(found[1]):
        value: bool | None = True
        for name in _AND.split(part):
            value = _both(value, _name(name))
        result = _either(result, value)
    return result


def _name(text: str) -> bool | None:
    found = _NAME.fullmatch(text)
    if found is None:
        return None
    word = found[2].casefold()
    value = True if word in _SERVER else False if word in _NOT_SERVER else None
    return _negate(value) if len(found[1].split()) % 2 else value


def _negate(value: bool | None) -> bool | None:
    return None if value is None else not value


def _both(left: bool | None, right: bool | None) -> bool | None:
    if left is False or right is False:
        return False
    return True if left and right else None


def _either(left: bool | None, right: bool | None) -> bool | None:
    return _negate(_both(_negate(left), _negate(right)))
