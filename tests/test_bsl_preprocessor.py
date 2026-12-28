"""Ветки `#Если` и директивы расширений: что из модуля исполняет сервер."""

import pytest

from kd_rules_mcp.kd2.bsl_preprocessor import apply_edits, broken_directive, server_text


@pytest.mark.parametrize(
    ("code", "kept", "unclear"),
    [
        ("#Если Сервер Тогда\nА\n#Иначе\nБ\n#КонецЕсли\nВ", "АВ", False),
        ("#Если Клиент Тогда\nА\n#ИначеЕсли Сервер Тогда\nБ\n#Иначе\nВ\n#КонецЕсли", "Б", False),
        ("#Если Сервер Тогда\nА\n#ИначеЕсли Windows Тогда\nБ\n#КонецЕсли\nВ", "АВ", False),
        ("#Если Клиент Тогда\n#Если Windows Тогда\nА\n#КонецЕсли\n#КонецЕсли\nБ", "Б", False),
        ("#Если Windows Тогда\nА\n#ИначеЕсли Клиент Тогда\nБ\n#Иначе\nВ\n#КонецЕсли", "АВ", True),
        ("#Если Windows Или Сервер Тогда // Клиент\nА\n#Иначе\nБ\n#КонецЕсли", "А", False),
        ("#Если Не Не Сервер Тогда\nА\n#Иначе\nБ\n#КонецЕсли", "А", False),
        ("#If Client Or ThinClient Then\nА\n#ElsIf Server Then\nБ\n#EndIf", "Б", False),
        ("#Если Сервер\nА\n#КонецЕсли", "А", True),
        ("#Если Сервер Тогда\nА\n#ИначеЕсли Клиент Тогда\nБ\n#Иначе\nВ\n#КонецЕсли", "А", False),
        ("#Если Сервер Тогда\nА\n#ИначеЕсли Сервер Тогда\nБ\n#КонецЕсли", "А", False),
        ("#Если Клиент Тогда\n#Если Сервер Тогда\nА\n#КонецЕсли\nБ\n#КонецЕсли\nВ", "В", False),
        ("#Если Windows Тогда\n#Если Сервер Тогда\nА\n#КонецЕсли\nБ\n#КонецЕсли\nВ", "АБВ", True),
        ("#Если ВнешнееСоединение Тогда\nА\n#КонецЕсли\nБ", "Б", False),
        ("#Если Не МобильныйАвтономныйСервер Тогда\nА\n#КонецЕсли", "А", False),
        ("#Область Имя\nА\n#КонецОбласти\n#Иначе\nБ", "АБ", False),
        ("#Если Клиент Тогда\nА", "", False),
        ("// #Если Клиент Тогда\nА", "//#ЕслиКлиентТогдаА", False),
    ],
)
def test_server_branches(code: str, kept: str, unclear: bool) -> None:
    result = server_text(code)
    assert "".join(result.text.split()) == kept
    assert bool(result.unclear) == unclear
    assert len(result.text) == len(code) and result.text.count("\n") == code.count("\n")


@pytest.mark.parametrize(
    ("code", "kept"),
    [
        ("А\n#Удаление\nБ\n#КонецУдаления\n#Вставка\nВ\n#КонецВставки\nГ", "АВГ"),
        ("А\n#Delete\nБ\n#EndDelete\n#Insert\nВ\n#EndInsert", "АВ"),
        ("А\n#Удаление\n#Если Сервер Тогда\nБ\n#КонецЕсли\n#КонецУдаления\nВ", "АВ"),
        ("А\n// #Удаление\nБ\n// #КонецУдаления", "А//#УдалениеБ//#КонецУдаления"),
    ],
)
def test_edits(code: str, kept: str) -> None:
    result = apply_edits(code)
    assert "".join(result.split()) == kept
    assert len(result) == len(code) and result.count("\n") == code.count("\n")


@pytest.mark.parametrize(
    ("code", "word"),
    [
        ("#Если Сервер Тогда\n#Область А\n#Иначе\n#КонецОбласти\n#КонецЕсли", ""),
        ("#Удаление\n#Если Сервер Тогда\n#КонецУдаления", ""),
        ("// #Если Сервер Тогда", ""),
        ("#Если Сервер Тогда\n#Если Клиент Тогда\n#КонецЕсли", "#Если"),
        ("#Удаление\nА", "#Удаление"),
        ("А\n#КонецУдаления", "#КонецУдаления"),
        ("#Иначе\nА", "#Иначе"),
        ("#Если Сервер Тогда\n#КонецЕсли\n#КонецЕсли", "#КонецЕсли"),
    ],
)
def test_broken_directive(code: str, word: str) -> None:
    assert broken_directive(code) == word
