"""`handlers_extension_build`: новая БСП исполняет обработчики из файла правил."""

import hashlib
import json
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from lxml import etree

from kd_rules_mcp.authoring.handlers_extension import MANIFEST
from kd_rules_mcp.errors import Kd2Error, WorkspacePathError
from kd_rules_mcp.service import Kd2Service, Settings
from kd_rules_mcp.structures.handler_modules import (
    MODULE,
    UNKNOWN,
    body_fingerprint,
    read_handler_modules,
    read_routines,
)
from tests.test_handler_modules import (
    BEFORE,
    BODY,
    DUMP,
    EXECUTOR,
    ITEMS,
    NEW,
    OLD,
    procedure,
    processor,
    rules_xml,
)
from tests.test_save_guard import link_folder
from tests.test_validation_exchange_plan import exchange, pko

HEAD = (
    '<?xml version="1.0" encoding="UTF-8"?>\n<MetaDataObject xmlns="http://v8.1c.ru/8.3/MDClasses" '
    'xmlns:v8="http://v8.1c.ru/8.1/data/core" version="2.20">'
)
MANAGER = (
    "Процедура УстановитьМенеджерОбработчиковКонвертации(ОбработкаОбменаДанными, "
    "СтруктураНастроекОбмена) Экспорт\nКонецПроцедуры\n"
)
AFTER = "<ПослеЗагрузки>Объект.Артикул = 1;</ПослеЗагрузки>"
EXPORT = "кд2о_Обмен_Выгрузка"
IMPORT = "кд2о_Обмен_Загрузка"


def uuid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


def configuration(root: Path, executor: str, processors: dict[str, str]) -> None:
    """Синтетическая выгрузка с тем, что нужно сборке: режимы, язык, общий модуль, исполнитель."""
    shutil.copytree(DUMP / "main", root)
    path = root / "Configuration.xml"
    text = path.read_text("utf-8")
    text = text.replace("<Configuration>", f'<Configuration uuid="{uuid(1)}">').replace(
        "</Properties>",
        "<DefaultLanguage>Language.Русский</DefaultLanguage>"
        "<CompatibilityMode>Version8_3_27</CompatibilityMode>"
        "<InterfaceCompatibilityMode>Taxi</InterfaceCompatibilityMode></Properties>",
        1,
    )
    path.write_text(text, "utf-8")
    (root / "Languages").mkdir()
    (root / "Languages" / "Русский.xml").write_text(
        f'{HEAD}<Language uuid="{uuid(2)}"><Properties><Name>Русский</Name>'
        "<LanguageCode>ru</LanguageCode></Properties></Language></MetaDataObject>",
        "utf-8",
    )
    flags = "".join(
        f"<{name}>{value}</{name}>"
        for name, value in (
            ("Global", "false"),
            ("ClientManagedApplication", "false"),
            ("Server", "true"),
            ("ExternalConnection", "true"),
            ("ClientOrdinaryApplication", "true"),
            ("ServerCall", "false"),
        )
    )
    module = root / "CommonModules" / "ОбменДаннымиСервер"
    (module / "Ext").mkdir(parents=True)
    module.with_suffix(".xml").write_text(
        f'{HEAD}<CommonModule uuid="{uuid(3)}"><Properties><Name>ОбменДаннымиСервер</Name>{flags}'
        "</Properties></CommonModule></MetaDataObject>",
        "utf-8",
    )
    (module / "Ext" / "Module.bsl").write_text(MANAGER, "utf-8-sig")
    processor(root, EXECUTOR, executor)
    (root / "DataProcessors" / f"{EXECUTOR}.xml").write_text(
        f"{HEAD}<DataProcessor><ChildObjects><Attribute><Name>ОбработчикиВыгрузки</Name></Attribute>"
        "<Attribute><Name>ОбработчикиЗагрузки</Name></Attribute></ChildObjects></DataProcessor>"
        "</MetaDataObject>",
        "utf-8",
    )
    for name, code in processors.items():
        processor(root, name, code)


class Stand:
    """Сервис, выгрузка и открытые правила; `build` — вызов инструмента."""

    def __init__(self, tmp_path: Path, executor: str, processors: dict[str, str]) -> None:
        self.root = tmp_path / "cf"
        configuration(self.root, executor, processors)
        self.folder = tmp_path / "rules"
        self.folder.mkdir()
        self.service = Kd2Service(
            Settings(cache_dir=tmp_path / "cache", workspace=tmp_path / "workspace")
        )
        self.service.structure_load_xml("base", str(self.root), [], False)
        self.kit = tmp_path / "workspace" / "kit"

    def open(self, name: str, xml: bytes) -> str:
        path = self.folder / f"{name}.xml"
        path.write_bytes(xml)
        return self.service.rules_open(str(path))["project_id"]

    def build(self, project: str, correspondent: str | None = None, **options) -> dict:
        return self.service.handlers_extension_build(
            project, "base", "kit", correspondent, **options
        )

    def module(self, name: str) -> str:
        path = self.kit / "extension" / "DataProcessors" / name / "Ext" / "ObjectModule.bsl"
        return path.read_text("utf-8-sig")


Make = Callable[..., Stand]


@pytest.fixture
def stand(tmp_path: Path) -> Make:
    def make(executor: str = NEW, **processors: str) -> Stand:
        return Stand(tmp_path, executor, processors)

    return make


def both(events: str) -> tuple[bytes, bytes]:
    """Правила этой базы и встречные: их приёмник — эта же конфигурация."""
    back = exchange(pko("Товары", ITEMS, ITEMS, extra=events), source="Другая", target="Тестовая")
    return rules_xml(events), back


def test_builds_both_processors_and_interception(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="", Обмен_Загрузка="")
    own, back = both(BODY + AFTER)
    result = base.build(base.open("ExchangeRules", own), base.open("Correspondent", back))
    assert result["warnings"] == [] and result["exchange_plan"] == "Обмен"
    assert [(p["name"], p["replaces"], p["handlers"]) for p in result["processors"]] == [
        (EXPORT, "Обмен_Выгрузка", 1),
        (IMPORT, "Обмен_Загрузка", 1),
    ]
    # Выгрузочное событие встречных правил исполняет другая база: в модуль оно не попадает.
    exported = {r.name for r in read_routines(base.module(EXPORT)) if r.exported}
    imported = {r.name for r in read_routines(base.module(IMPORT)) if r.exported}
    assert BEFORE in exported and BEFORE not in imported
    assert "ПКО_Товары_ПослеЗагрузкиОбъекта" in imported - exported
    assert {"Конструктор", "Деструктор"} <= exported & imported
    hook = (base.kit / "extension/CommonModules/ОбменДаннымиСервер/Ext/Module.bsl").read_text(
        "utf-8-sig"
    )
    assert '&После("УстановитьМенеджерОбработчиковКонвертации")' in hook
    assert 'ИмяПланаОбмена <> "Обмен"' in hook
    assert f'ОбработчикиВыгрузки = "{EXPORT}"' in hook
    assert f'ОбработчикиЗагрузки = "{IMPORT}"' in hook


def test_handler_text_and_algorithm_call_are_kept(stand: Make) -> None:
    """Алгоритм исполняется в процедуре обработчика и видит её переменные: вызов не переписан."""
    base = stand(Обмен_Выгрузка="")
    text = 'Имя = "а\n\t|б"; // причина\nВыполнить(Алгоритмы.Общий);'
    xml = rules_xml(
        f"<ПередВыгрузкой>{text}</ПередВыгрузкой>",
        algorithms='<Алгоритм Имя="Общий"><Текст>Отказ = Истина;</Текст></Алгоритм>',
    )
    result = base.build(base.open("ExchangeRules", xml))
    assert result["algorithms"] == 1
    module = base.module(EXPORT)
    assert text in module and "Процедура Общий" not in module
    (item,) = [r for r in read_routines(module) if r.name == BEFORE]
    assert body_fingerprint(item.body) == body_fingerprint(text)


def test_plan_without_typical_processors_uses_exact_names(stand: Make) -> None:
    """БСП ищет обработку по имени до перехвата, поэтому своему плану нужны точные имена."""
    base = stand()
    own, back = both(BODY)
    result = base.build(base.open("ExchangeRules", own), base.open("Correspondent", back))
    # Загрузочных обработчиков нет, но без обработки обмен не начнётся: она собирается пустой.
    assert [(p["name"], p["replaces"], p["handlers"]) for p in result["processors"]] == [
        ("Обмен_Выгрузка", None, 1),
        ("Обмен_Загрузка", None, 0),
    ]
    assert not (base.kit / "extension" / "CommonModules").exists()
    alone = base.build(base.open("ExchangeRules", own), overwrite=True)
    assert "загрузка по этому плану не начнётся" in alone["warnings"][0]
    assert not (base.kit / "extension/DataProcessors/Обмен_Загрузка.xml").exists()


def test_disabled_rule_is_left_out(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="")
    xml = exchange(
        pko("Товары", ITEMS, ITEMS, extra=BODY)
        + pko("Старые", ITEMS, ITEMS, extra=BODY, attrs=' Отключить="true"')
    )
    base.build(base.open("ExchangeRules", xml))
    assert BEFORE in base.module(EXPORT) and "Старые" not in base.module(EXPORT)


def test_xml_is_consistent(stand: Make) -> None:
    """Каждый объект состава описан, UUID не повторяются, заимствования ссылаются на основную."""
    base = stand(Обмен_Выгрузка="")
    base.build(base.open("ExchangeRules", rules_xml(BODY)))
    root = base.kit / "extension"
    md = "{http://v8.1c.ru/8.3/MDClasses}"
    listed = etree.parse(str(root / "Configuration.xml")).find(f".//{md}ChildObjects")
    assert listed is not None
    children = {(etree.QName(item).localname, item.text) for item in listed}
    assert children == {
        ("Language", "Русский"),
        ("CommonModule", "ОбменДаннымиСервер"),
        ("DataProcessor", EXPORT),
    }
    texts = [path.read_text("utf-8") for path in root.rglob("*.xml")]
    assert len(texts) == len(children) + 1
    own = [value for text in texts for value in re.findall(r' uuid="([^"]+)"', text)]
    own += [v for text in texts for v in re.findall(r"<xr:(?:TypeId|ValueId)>([^<]+)", text)]
    assert len(own) == len(set(own))
    module = (root / "CommonModules/ОбменДаннымиСервер.xml").read_text("utf-8")
    assert f"<ExtendedConfigurationObject>{uuid(3)}<" in module
    config = (root / "Configuration.xml").read_text("utf-8")
    assert "<InterfaceCompatibilityMode>Taxi<" in config


def test_repeat_build_is_identical_and_needs_overwrite(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="")
    project = base.open("ExchangeRules", rules_xml(BODY))
    first = base.build(project)
    files = {p: p.read_bytes() for p in base.kit.rglob("*") if p.is_file()}
    with pytest.raises(Kd2Error, match="overwrite"):
        base.build(project)
    (base.kit / "заметка.txt").write_text("моё", "utf-8")
    assert base.build(project, overwrite=True)["version"] == first["version"]
    assert {p: p.read_bytes() for p in files} == files
    assert (base.kit / "заметка.txt").is_file()
    manifest = json.loads((base.kit / "manifest.json").read_text("utf-8"))
    for path, digest in manifest["files"].items():
        assert hashlib.sha256((base.kit / path).read_bytes()).hexdigest() == digest
    changed = base.open("Changed", rules_xml(BODY.replace("Истина", "Ложь")))
    assert base.build(changed, overwrite=True)["version"] != first["version"]


@pytest.mark.parametrize("folder", [".history/kit", ".projects/kit", ".History"])
def test_build_refuses_service_folders(stand: Make, folder: str) -> None:
    base = stand(Обмен_Выгрузка="")
    project = base.open("ExchangeRules", rules_xml(BODY))
    with pytest.raises(WorkspacePathError, match="служебная папка"):
        base.service.handlers_extension_build(project, "base", folder, None)
    assert not (base.service.workspace.root / folder).exists()


@pytest.mark.parametrize("depth", ["extension", "extension/DataProcessors"])
def test_build_does_not_write_through_link(stand: Make, tmp_path: Path, depth: str) -> None:
    """Внутри папки комплекта стоит ссылка: отказ до первой записи, прежний комплект цел."""
    base = stand(Обмен_Выгрузка="")
    project = base.open("ExchangeRules", rules_xml(BODY))
    outside = tmp_path / "outside"
    outside.mkdir()
    link = base.kit / depth
    link.parent.mkdir(parents=True)
    link_folder(link, outside)
    with pytest.raises(WorkspacePathError, match="ссылка"):
        base.build(project)
    assert list(outside.iterdir()) == [] and not (base.kit / MANIFEST).exists()
    if sys.platform == "win32":
        link.rmdir()
    else:
        link.unlink()
    # Часть готового комплекта перенесли и поставили на её место ссылку.
    base.build(project)
    moved = tmp_path / "moved"
    shutil.move(link, moved)
    link_folder(link, moved)
    kept = {
        path: path.read_bytes()
        for folder in (base.kit, moved)
        for path in folder.rglob("*")
        if path.is_file()
    }
    changed = base.open("Changed", rules_xml(BODY.replace("Истина", "Ложь")))
    with pytest.raises(WorkspacePathError, match="ссылка"):
        base.build(changed, overwrite=True)
    assert kept == {path: path.read_bytes() for path in kept}


def test_build_refuses_link_in_place_of_dropped_file(stand: Make, tmp_path: Path) -> None:
    """Ссылка стоит на месте обработки, которой в новом комплекте нет: отказ, прежний цел."""
    base = stand(Обмен_Выгрузка="", Обмен_Загрузка="")
    own, back = both(BODY + AFTER)
    project = base.open("ExchangeRules", own)
    base.build(project, base.open("Correspondent", back))
    link = base.kit / "extension" / "DataProcessors" / IMPORT
    moved = tmp_path / "moved"
    shutil.move(link, moved)
    link_folder(link, moved)
    kept = {
        path: path.read_bytes()
        for folder in (base.kit, moved)
        for path in folder.rglob("*")
        if path.is_file()
    }
    with pytest.raises(WorkspacePathError, match="ссылка"):
        base.build(project, overwrite=True)
    assert kept == {path: path.read_bytes() for path in kept}


def test_manifest_names_outside_kit_are_ignored(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="")
    project = base.open("ExchangeRules", rules_xml(BODY))
    base.build(project)
    foreign = base.kit.parent / "чужой.txt"
    foreign.write_text("чужое", "utf-8")
    manifest = json.loads((base.kit / MANIFEST).read_text("utf-8"))
    manifest["files"] |= {"../чужой.txt": "", str(foreign): "", "": ""}
    (base.kit / MANIFEST).write_text(json.dumps(manifest), "utf-8")
    base.build(project, overwrite=True)
    assert foreign.read_text("utf-8") == "чужое"


def test_foreign_folder_is_not_overwritten(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="")
    foreign = base.kit / "extension" / "Configuration.xml"
    foreign.parent.mkdir(parents=True)
    foreign.write_text("чужое", "utf-8")
    project = base.open("ExchangeRules", rules_xml(BODY))
    for overwrite in (False, True):
        with pytest.raises(Kd2Error, match="не из комплекта"):
            base.build(project, overwrite=overwrite)
    assert foreign.read_text("utf-8") == "чужое"


@pytest.mark.parametrize(
    ("executor", "reason"),
    [(OLD, "расширение не нужно"), ("Процедура Иное()\nКонецПроцедуры\n", "не опознан")],
)
def test_refuses_where_extension_makes_no_sense(stand: Make, executor: str, reason: str) -> None:
    base = stand(executor)
    with pytest.raises(Kd2Error, match=reason):
        base.build(base.open("ExchangeRules", rules_xml(BODY)))


def test_refuses_unknown_plan_empty_rules_and_long_name(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="")
    project = base.open("ExchangeRules", rules_xml(BODY))
    with pytest.raises(Kd2Error, match="не найден"):
        base.build(project, exchange_plan="НетТакого")
    with pytest.raises(Kd2Error, match="длиннее"):
        base.build(project, prefix="я" * 75)
    with pytest.raises(Kd2Error, match="Префикс"):
        base.build(project, prefix="1-")
    with pytest.raises(Kd2Error, match="нет включённых обработчиков"):
        base.build(base.open("Empty", rules_xml()))
    assert not base.kit.exists()


def test_same_procedure_name_is_refused(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="")
    xml = exchange(
        pko("Товары-1", ITEMS, ITEMS, extra=BODY) + pko("Товары+1", ITEMS, ITEMS, extra=BODY)
    )
    with pytest.raises(Kd2Error, match="одно имя процедуры"):
        base.build(base.open("ExchangeRules", xml))


def test_warns_about_event_of_rules_loading_and_wrong_side(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="")
    head = "<ПослеЗагрузкиПравилОбмена>Параметры.Вставить(1);</ПослеЗагрузкиПравилОбмена>"
    result = base.build(base.open("ExchangeRules", rules_xml(BODY, head=head)))
    assert "ПослеЗагрузкиПравилОбмена" in "".join(result["warnings"])
    foreign = exchange(pko("Товары", ITEMS, ITEMS, extra=BODY), source="Другая", target="Тестовая")
    result = base.build(base.open("Foreign", foreign), overwrite=True)
    assert "«Другая»" in "".join(result["warnings"])


def test_validation_sees_installed_extension(stand: Make) -> None:
    """Структура с расширением комплекта: сверяется его обработка, а не типовая."""
    base = stand(Обмен_Выгрузка=procedure(BEFORE, "Отказ = Ложь;"))
    project = base.open("ExchangeRules", rules_xml(BODY))

    def issues(rules: str, structure: str) -> list[dict]:
        report = base.service.rules_validate(rules, structure, None, None, "handlers.module", 0, 50)
        return report["issues"]["items"]

    assert [item["check"] for item in issues(project, "base")] == ["handlers.module_text"]
    base.build(project)
    extension = base.kit / "extension"
    modules = read_handler_modules([base.root, extension])
    assert modules.mode == MODULE and modules.redirects == {"обмен_выгрузка": EXPORT}
    base.service.structure_load_xml("both", str(base.root), [str(extension)], False)
    assert issues(project, "both") == []
    ahead = base.open("Ahead", rules_xml(BODY.replace("Истина", "Неопределено")))
    (found,) = issues(ahead, "both")
    assert found["check"] == "handlers.module_text" and EXPORT in found["message"]
    # Повторная сборка по структуре со своим расширением даёт тот же комплект.
    again = base.service.handlers_extension_build(project, "both", "again")
    assert again["processors"][0]["replaces"] == "Обмен_Выгрузка"


@pytest.mark.parametrize(
    "hook",
    [
        '&Вместо("УстановитьМенеджерОбработчиковКонвертации")\nПроцедура А(О, С)\nКонецПроцедуры\n',
        '&После("УстановитьМенеджерОбработчиковКонвертации")\nПроцедура А(О, С)\n'
        "\tО.ОбработчикиВыгрузки = Имя(С);\nКонецПроцедуры\n",
    ],
)
def test_foreign_interception_makes_mode_unknown(stand: Make, tmp_path: Path, hook: str) -> None:
    base = stand(Обмен_Выгрузка="")
    path = tmp_path / "ext" / "CommonModules" / "ОбменДаннымиСервер" / "Ext" / "Module.bsl"
    path.parent.mkdir(parents=True)
    path.write_text(hook, "utf-8-sig")
    assert read_handler_modules([base.root, tmp_path / "ext"]).mode == UNKNOWN
    path.write_text("// УстановитьМенеджерОбработчиковКонвертации\n", "utf-8-sig")
    assert read_handler_modules([base.root, tmp_path / "ext"]).mode == MODULE


def test_warns_that_typical_import_stays(stand: Make) -> None:
    base = stand(Обмен_Выгрузка="", Обмен_Загрузка="")
    result = base.build(base.open("ExchangeRules", rules_xml(BODY)))
    assert len(result["processors"]) == 1
    assert "исполнит типовая обработка «Обмен_Загрузка»" in result["warnings"][0]
