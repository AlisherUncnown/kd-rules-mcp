"""Расширение, с которым новая БСП исполняет обработчики правил КД 2 из файла правил.

БСП 3.1.12.381 вызывает процедуры обработок `<План>_Выгрузка` и `<План>_Загрузка`, а текст из
правил не исполняет (`structures/handler_modules.py`). Имя обработки исполнитель берёт из своих
реквизитов `ОбработчикиВыгрузки` и `ОбработчикиЗагрузки`, типовое подставляет только в пустые
(БСП381:13450–13471); заполняет их `ОбменДаннымиСервер.УстановитьМенеджерОбработчиковКонвертации`
(ОДС381:5059–5099). Расширение приносит свою обработку, собранную из файла правил, и дополняет эту
процедуру. `ОДС381:N` — строки `ОбменДаннымиСервер`, `СПС381:N` — `СтандартныеПодсистемыСервер`
в БСП 3.1.12.381.

Плану без типовой обработки перехват не нужен и не поможет: БСП ищет обработку по имени раньше и
без неё прекращает обмен (ОДС381:8511–8523). Обработка расширения получает там ровно это имя.

Здесь только сборка файлов: в базу ничего не ставится, выгрузка конфигурации читается.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib.metadata import version as package_version
from importlib.resources import files
from pathlib import Path
from string import Template

from lxml import etree

from kd_rules_mcp.authoring.ed.hook import bsl_string, valid_identifier
from kd_rules_mcp.authoring.ed.identity import IdentityMap, logical_path, make_identity_map
from kd_rules_mcp.authoring.ed.instruction import extension_version_probe, table
from kd_rules_mcp.authoring.ed.manifest import json_bytes
from kd_rules_mcp.authoring.ed.model import AuthoringPreconditionError
from kd_rules_mcp.authoring.ed.xml_dump import (
    Description,
    adopted_xml,
    customization_xml,
    manager_compatibility_modes,
    new_object,
    node,
    profile_template,
    read_description,
    serialize,
)
from kd_rules_mcp.errors import Kd2Error
from kd_rules_mcp.kd2.model import ExchangeRules
from kd_rules_mcp.links import refuse_links
from kd_rules_mcp.structures.handler_modules import (
    EXECUTOR,
    EXPORT_ATTRIBUTE,
    EXPORT_SUFFIX,
    IMPORT_ATTRIBUTE,
    IMPORT_SUFFIX,
    MANAGER_METHOD,
    MANAGER_MODULE,
    read_routines,
)
from kd_rules_mcp.validation.exchange_plan import enabled_handlers
from kd_rules_mcp.validation.handler_modules import SOURCE, TARGET, event_side
from kd_rules_mcp.validation.handlers import (
    ALGORITHM_EVENT,
    Handler,
    collect_handlers,
    common_procedures,
)

FORMAT = "kd2-handlers-extension/1"
MANIFEST = "manifest.json"
INSTRUCTION = "ИНСТРУКЦИЯ.md"
DEFAULT_PREFIX = "кд2о_"
AFTER_RULES_LOAD = "ПослеЗагрузкиПравилОбмена"
# Длина имени объекта метаданных в конфигураторе.
_NAME_LIMIT = 80

# Переменные отладочного модуля КД и то, чем их заполняет типовой `Конструктор`: имя → есть ли
# реквизит у исполнителя всегда. Остальные типовой код читает в попытке.
_VARIABLES: tuple[tuple[str, bool], ...] = (
    ("Параметры", True),
    ("Запросы", True),
    ("Алгоритмы", True),
    ("Правила", True),
    ("ТаблицаПравилВыгрузки", True),
    ("ТаблицаНастройкиПараметров", True),
    ("КомментарийПриВыгрузкеДанных", True),
    ("КомментарийПриЗагрузкеДанных", True),
    ("ДатаНачала", False),
    ("ДатаОкончания", False),
    ("ДатаВыгрузкиДанных", False),
    ("УзелДляОбмена", False),
)
_OWNER = "ОбщиеПроцедурыФункции"
_SERVICE_METHODS = ("ВыгрузитьИнформациюОТипах", "Конструктор", "Деструктор")


@dataclass(frozen=True, slots=True)
class HandlersHost:
    """Что нужно от основной конфигурации; расширения сюда не входят."""

    configuration: Description
    language: Description
    module: Description
    compatibility_mode: str
    interface_compatibility_mode: str
    processors: frozenset[str]  # имена обработок без учёта регистра


@dataclass(frozen=True, slots=True)
class Side:
    """Одно направление: обработка расширения и её обработчики."""

    direction: str  # export | import
    processor: str
    default: str  # имя, которое БСП ищет сама
    handlers: tuple[Handler, ...]

    @property
    def intercepted(self) -> bool:
        return self.processor != self.default

    @property
    def flag(self) -> str:
        """Признак направления в `СтруктураНастроекОбмена`."""
        action = "Выгрузку" if self.direction == "export" else "Загрузку"
        return f"Производить{action}Данных"

    @property
    def attribute(self) -> str:
        """Реквизит исполнителя с именем обработки."""
        return EXPORT_ATTRIBUTE if self.direction == "export" else IMPORT_ATTRIBUTE


@dataclass(frozen=True, slots=True)
class HandlersKit:
    """Файлы комплекта по относительным путям и сведения для ответа."""

    files: Mapping[str, bytes]
    extension_name: str
    version: str
    sides: tuple[Side, ...]
    algorithms: int
    warnings: list[str] = field(default_factory=list)


def read_handlers_host(root: Path) -> HandlersHost:
    """Читает описания из выгрузки основной конфигурации и проверяет место перехвата."""

    def take(path: str, kind: str, name: str | None = None) -> Description:
        file = root / path
        if not file.is_file():
            raise Kd2Error(f"В выгрузке конфигурации нет {path}")
        try:
            return read_description(path, file.read_text("utf-8-sig"), kind, name)
        except AuthoringPreconditionError as error:
            raise _profile_error(error) from error

    configuration = take("Configuration.xml", "Configuration")
    try:
        modes = manager_compatibility_modes(configuration)
    except AuthoringPreconditionError as error:
        raise _profile_error(error) from error
    language_name = configuration.props.get("DefaultLanguage", "").removeprefix("Language.")
    language = take(f"Languages/{language_name}.xml", "Language", language_name)
    module = take(f"CommonModules/{MANAGER_MODULE}.xml", "CommonModule", MANAGER_MODULE)
    code = root / "CommonModules" / MANAGER_MODULE / "Ext" / "Module.bsl"
    routines = read_routines(code.read_text("utf-8-sig")) if code.is_file() else []
    if not any(r.exported and r.name.casefold() == MANAGER_METHOD.casefold() for r in routines):
        raise Kd2Error(
            f"В модуле {MANAGER_MODULE} нет экспортной процедуры {MANAGER_METHOD}: подставить "
            "обработку расширения негде"
        )
    folder = root / "DataProcessors"
    executor = folder / f"{EXECUTOR}.xml"
    text = executor.read_text("utf-8-sig") if executor.is_file() else ""
    missing = [a for a in (EXPORT_ATTRIBUTE, IMPORT_ATTRIBUTE) if f"<Name>{a}</Name>" not in text]
    if missing:
        raise Kd2Error(f"У обработки {EXECUTOR} нет реквизитов: {', '.join(missing)}")
    names = frozenset(path.stem.casefold() for path in folder.glob("*.xml"))
    return HandlersHost(configuration, language, module, *modes, names)


def _profile_error(error: AuthoringPreconditionError) -> Kd2Error:
    return Kd2Error("; ".join(f"{f.file}: {f.message}" for f in error.failures))


def build_handlers_extension(
    host: HandlersHost,
    plan: str,
    exchange: ExchangeRules,
    correspondent: ExchangeRules | None = None,
    *,
    prefix: str = DEFAULT_PREFIX,
) -> HandlersKit:
    """Собирает повторяемые байты комплекта; на диск не пишет.

    `exchange` — правила, по которым база выгружает, `correspondent` — правила, по которым
    выгружает вторая база: их загрузочные события исполняет эта.
    """
    if not valid_identifier(prefix):
        raise Kd2Error(f"Префикс «{prefix}» не годится для имён объектов 1С")
    name = f"{prefix}{plan}"
    warnings: list[str] = []
    sides: list[Side] = []
    for direction, rules, side, suffix in (
        ("export", exchange, SOURCE, EXPORT_SUFFIX),
        ("import", correspondent, TARGET, IMPORT_SUFFIX),
    ):
        default = plan + suffix
        typical = default.casefold() in host.processors
        if rules is None:
            warnings.append(
                "Правила корреспондента не переданы: "
                + (
                    f"загрузочные обработчики исполнит типовая обработка «{default}»"
                    if typical
                    else f"обработки «{default}» в конфигурации нет, загрузка по этому плану не "
                    "начнётся"
                )
            )
            continue
        handlers = _side_handlers(rules, side)
        if not handlers and typical:
            # Вызывать нечего: типовой обработки достаточно.
            continue
        sides.append(Side(direction, prefix + default if typical else default, default, handlers))
        if typical and any(item.event == AFTER_RULES_LOAD for item in handlers):
            warnings.append(
                f"Событие «{AFTER_RULES_LOAD}» при загрузке правил в базу исполнит типовая "
                f"обработка «{default}», а не расширение: если её процедура отличается от файла "
                "или отсутствует, результат будет другим"
            )
    if not sides:
        raise Kd2Error(
            "В правилах нет включённых обработчиков, которые исполняет эта база: расширение не "
            "нужно"
        )
    long = [n for n in (name, *(side.processor for side in sides)) if len(n) > _NAME_LIMIT]
    if long:
        raise Kd2Error(
            f"Имя «{long[0]}» длиннее {_NAME_LIMIT} знаков: передайте более короткий префикс"
        )
    warnings += _configuration_warnings(host, exchange, correspondent)

    modules = {side.processor: processor_module(side) for side in sides}
    hook = hook_module(prefix, plan, sides)
    # Версия — от содержания, которое ставится в базу: меняются обработчики — меняется версия.
    digest = hashlib.sha256(
        json_bytes({"modules": modules, "hook": hook, "extension": name})
    ).hexdigest()
    version = digest[:12]
    result = _extension_files(host, name, prefix, version, sides, hook)
    for processor, text in modules.items():
        result[f"extension/DataProcessors/{processor}/Ext/ObjectModule.bsl"] = _bsl(text)
    algorithms = sum(
        1
        for rules in (exchange, correspondent)
        if rules is not None
        for item in collect_handlers(rules)
        if item.event == ALGORITHM_EVENT
    )
    result[INSTRUCTION] = _instruction(host, name, plan, version, sides, algorithms).encode()
    result[MANIFEST] = json_bytes(
        {
            "format": FORMAT,
            "server_version": package_version("kd-rules-mcp"),
            "exchange_plan": plan,
            "extension": {"name": name, "prefix": prefix, "version": version},
            "configuration": {
                "name": host.configuration.name,
                "version": host.configuration.props.get("Version", ""),
            },
            "processors": [
                {
                    "direction": side.direction,
                    "name": side.processor,
                    "replaces": side.default if side.intercepted else None,
                    "handlers": len(side.handlers),
                }
                for side in sides
            ],
            "files": {path: hashlib.sha256(data).hexdigest() for path, data in result.items()},
        }
    )
    return HandlersKit(
        dict(sorted(result.items())), name, version, tuple(sides), algorithms, warnings
    )


def _side_handlers(rules: ExchangeRules, side: str) -> tuple[Handler, ...]:
    """Обработчики включённых правил, которые исполняет эта сторона; алгоритмы — не события."""
    enabled = enabled_handlers(rules)
    found = [
        item
        for item in collect_handlers(rules)
        if item.event != ALGORITHM_EVENT
        and (item.address, item.event) in enabled
        and event_side(item.address, item.event) == side
    ]
    seen: dict[str, Handler] = {}
    for item in found:
        other = seen.setdefault(item.procedure.casefold(), item)
        if other is not item:
            raise Kd2Error(
                f"«{item.event}» у {other.address} и {item.address} получают одно имя процедуры "
                f"«{item.procedure}»: БСП вызывает обработчик по имени и их не различит. "
                "Измените код одного из правил"
            )
    return tuple(found)


def _configuration_warnings(
    host: HandlersHost, exchange: ExchangeRules, correspondent: ExchangeRules | None
) -> list[str]:
    """Правила не той стороны: обработчики соберутся, но база их не исполнит."""
    actual = host.configuration.name
    found = []
    pairs = [("Правила обмена выгружают из", exchange.source_name)]
    if correspondent is not None:
        pairs.append(("Правила корреспондента загружают в", correspondent.target_name))
    for label, expected in pairs:
        if expected and expected.casefold() != actual.casefold():
            found.append(f"{label} «{expected}», а расширение собрано для «{actual}»")
    return found


def processor_module(side: Side) -> str:
    """Модуль обработки: обработчики стороны и обвязка типовой обработки обмена."""
    lines = [
        "#Если Сервер Или ТолстыйКлиентОбычноеПриложение Или ВнешнееСоединение Тогда",
        "",
        "// Собрано сервером kd-rules-mcp из файла правил обмена. Правьте правила и собирайте",
        "// заново: БСП вызывает процедуры по именам, которые складывает из кодов правил.",
        "",
        f"Перем {_OWNER};",
        *(f"Перем {name};" for name, _ in _VARIABLES),
        "",
    ]
    for item in side.handlers:
        lines += [
            f"// {_one_line(item.address)}, {item.event}",
            *f"Процедура {item.procedure}({item.params}) Экспорт".splitlines(),
            *item.text.replace("\r\n", "\n").replace("\r", "\n").split("\n"),
            "КонецПроцедуры",
            "",
        ]
    lines += [*common_procedures(), "Процедура Конструктор(Владелец) Экспорт", ""]
    lines.append(f"\t{_OWNER} = Владелец;")
    for name, always in _VARIABLES:
        if always:
            lines.append(f"\t{name} = Владелец.{name};")
        else:
            lines += [
                "\tПопытка",
                f"\t\t{name} = Владелец.{name};",
                "\tИсключение",
                "\t\t// Реквизит есть не у каждого владельца.",
                f"\t\t{name} = Неопределено;",
                "\tКонецПопытки;",
            ]
    lines += [
        "",
        "КонецПроцедуры",
        "",
        "Процедура Деструктор() Экспорт",
        "",
        f"\t{_OWNER} = Неопределено;",
        "",
        "КонецПроцедуры",
        "",
        "// См. СтандартныеПодсистемыСервер."
        "ПриОпределенииМетодовРазрешенныхДляВызоваКакПроизвольныйКод",
        "Процедура ПриОпределенииМетодовРазрешенныхДляВызоваКакПроизвольныйКод(Методы) Экспорт",
        "",
        *(
            f'\tМетоды.Вставить("{name}");'
            for name in (*(item.procedure for item in side.handlers), *_SERVICE_METHODS)
        ),
        "",
        "КонецПроцедуры",
        "",
        "#КонецЕсли",
    ]
    return "\n".join(lines) + "\n"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def hook_module(prefix: str, plan: str, sides: Sequence[Side]) -> str:
    """Дополнение `УстановитьМенеджерОбработчиковКонвертации`; пусто — перехват не нужен.

    Условия выхода — как у самой процедуры (ОДС381:5061–5082): без них присваивание попало бы в
    обработку другого вида, у которой этих реквизитов нет.
    """
    replaced = [side for side in sides if side.intercepted]
    if not replaced:
        return ""
    lines = [
        f'&После("{MANAGER_METHOD}")',
        f"Процедура {prefix}{plan}_{MANAGER_METHOD}(ОбработкаОбменаДанными, "
        "СтруктураНастроекОбмена)",
        "",
        "\tОбменПоПравилам = Ложь;",
        '\tЕсли Не СтруктураНастроекОбмена.Свойство("ОбменПоПравиламКонвертацииОбъектов", '
        "ОбменПоПравилам)",
        "\t\tИли ОбменПоПравилам <> Истина",
        f"\t\tИли СтруктураНастроекОбмена.ИмяПланаОбмена <> {bsl_string(plan)} Тогда",
        "\t\tВозврат;",
        "\tКонецЕсли;",
        "",
    ]
    for side in replaced:
        lines += [
            f"\tЕсли СтруктураНастроекОбмена.{side.flag} = Истина Тогда",
            f"\t\tОбработкаОбменаДанными.{side.attribute} = {bsl_string(side.processor)};",
            "\tКонецЕсли;",
            "",
        ]
    return "\n".join([*lines, "КонецПроцедуры"]) + "\n"


def _extension_files(
    host: HandlersHost, name: str, prefix: str, version: str, sides: Sequence[Side], hook: str
) -> dict[str, bytes]:
    borrowed = [host.language, *([host.module] if hook else [])]
    keys = [f"DataProcessor/{side.processor}" for side in sides]
    paths = (
        "Configuration",
        *("Contained/" + item for item in profile_template()["class_ids"]),
        *(f"{item.kind}/{item.name}" for item in borrowed),
        *keys,
        *(
            f"{key}/GeneratedType/{category}/{role}"
            for key in keys
            for category in ("Object", "Manager")
            for role in ("TypeId", "ValueId")
        ),
    )
    identity = make_identity_map(
        host.configuration.uuid,
        name,
        paths,
        {f"{item.kind}/{item.name}": item.uuid for item in borrowed},
    )
    code = host.language.props["LanguageCode"]
    result = {
        "extension/Configuration.xml": customization_xml(
            name=name,
            synonym_text="Обработчики правил обмена из файла правил",
            prefix=prefix,
            version=version,
            language=host.language,
            compatibility_mode=host.compatibility_mode,
            interface_compatibility_mode=host.interface_compatibility_mode,
            children=[
                *((item.kind, item.name) for item in borrowed),
                *(("DataProcessor", side.processor) for side in sides),
            ],
            identity=identity,
        )
    }
    for item in borrowed:
        result[f"extension/{item.kind}s/{item.name}.xml"] = serialize(_adopted(item, identity))
    if hook:
        result[f"extension/CommonModules/{MANAGER_MODULE}/Ext/Module.bsl"] = _bsl(hook)
    for side in sides:
        result[f"extension/DataProcessors/{side.processor}.xml"] = _processor_xml(
            side, code, identity
        )
    return result


def _adopted(item: Description, identity: IdentityMap) -> etree._Element:
    root, _ = adopted_xml(item, identity)
    return root


def _processor_xml(side: Side, language_code: str, identity: IdentityMap) -> bytes:
    """Описание своей обработки без реквизитов и форм."""
    key = f"DataProcessor/{side.processor}"
    root, obj = new_object("DataProcessor", key, identity)
    info = node(obj, "InternalInfo")
    for category in ("Object", "Manager"):
        item = node(
            info,
            "xr:GeneratedType",
            name=f"DataProcessor{category}.{side.processor}",
            category=category,
        )
        for role in ("TypeId", "ValueId"):
            node(
                item,
                "xr:" + role,
                identity.objects[logical_path(f"{key}/GeneratedType/{category}/{role}")],
            )
    props = node(obj, "Properties")
    node(props, "Name", side.processor)
    title = "Обработчики выгрузки" if side.direction == "export" else "Обработчики загрузки"
    synonym_node = node(node(props, "Synonym"), "v8:item")
    node(synonym_node, "v8:lang", language_code)
    node(synonym_node, "v8:content", title)
    for tag, value in (
        ("Comment", None),
        ("UseStandardCommands", "false"),
        ("DefaultForm", None),
        ("AuxiliaryForm", None),
        ("IncludeHelpInContents", "false"),
        ("ExtendedPresentation", None),
        ("Explanation", None),
    ):
        node(props, tag, value)
    node(obj, "ChildObjects")
    return serialize(root)


def _bsl(text: str) -> bytes:
    return "\r\n".join(text.splitlines()).encode("utf-8-sig") + b"\r\n"


def _instruction(
    host: HandlersHost,
    name: str,
    plan: str,
    version: str,
    sides: Sequence[Side],
    algorithms: int,
) -> str:
    template = (
        files("kd_rules_mcp.authoring").joinpath("templates/handlers_instruction.md")
    ).read_text("utf-8")
    target = '1cv8 DESIGNER /IBConnectionString "<строка соединения>"'
    tail = ' /DisableStartupDialogs /Out "<каталог комплекта>/{0}.log"'
    tail += ' /DumpResult "<каталог комплекта>/{0}.result"'
    commands = {
        "load": '/LoadConfigFromFiles "<каталог комплекта>/extension" -Format Hierarchical',
        "check": "/CheckModules -Server -ExternalConnection -ThickClientOrdinaryApplication",
        "update": "/UpdateDBCfg",
    }
    directions = {"export": "Выгрузка", "import": "Загрузка"}
    return Template(template).substitute(
        extension_name=name,
        plan_name=plan,
        extension_version=version,
        configuration=f"{host.configuration.name} {host.configuration.props.get('Version', '')}",
        compatibility_mode=host.compatibility_mode,
        algorithms=algorithms,
        sides_table=table(
            ("Направление", "Обработка расширения", "Обработчиков", "Как база её находит"),
            [
                (
                    directions[side.direction],
                    side.processor,
                    len(side.handlers),
                    "перехват" if side.intercepted else "по имени, перехват не нужен",
                )
                for side in sides
            ],
        ),
        version_probe=extension_version_probe(name, version),
        probe_calls="\n".join(_probe(side) for side in sides),
        **{
            f"command_{key}": f'{target} {action} -Extension "{name}"{tail.format(key)}'
            for key, action in commands.items()
        },
    )


def _probe(side: Side) -> str:
    """Какую обработку подставит база: вызов той же процедуры, что и в обмене."""
    return "\n".join(
        (
            f"Настройки.{side.flag} = Истина;",
            f"Исполнитель = Обработки.{EXECUTOR}.Создать();",
            f"{MANAGER_MODULE}.{MANAGER_METHOD}(Исполнитель, Настройки);",
            f"Сообщить(Исполнитель.{side.attribute}); // Ожидается: {side.processor}",
            f"Проба = Обработки[{bsl_string(side.processor)}].Создать();",
            f"Настройки.{side.flag} = Ложь;",
        )
    )


def write_handlers_kit(kit: HandlersKit, folder: Path, *, overwrite: bool = False) -> None:
    """Пишет комплект; прежний комплект заменяется целиком, остальные файлы не трогаются.

    Ссылка на месте файла или папки нового или прежнего комплекта — отказ до первой записи и до
    удаления прежнего.
    """
    previous = _previous_files(folder)
    refuse_links(folder, sorted({*kit.files, *previous}))
    occupied = [path for path in kit.files if (folder / path).exists() and path not in previous]
    if occupied:
        raise Kd2Error(
            f"В каталоге «{folder.name}» уже есть «{occupied[0]}» не из комплекта "
            "handlers_extension_build: выберите другой каталог"
        )
    if previous and not overwrite:
        raise Kd2Error(
            f"В каталоге «{folder.name}» уже собран комплект; замена — только при overwrite=True"
        )
    for path in previous - set(kit.files):
        (folder / path).unlink(missing_ok=True)
        _remove_empty(folder, (folder / path).parent)
    for path, data in kit.files.items():
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _previous_files(folder: Path) -> set[str]:
    """Файлы прежнего комплекта по его манифесту; манифеста нет или он чужой — пусто."""
    try:
        value = json.loads((folder / MANIFEST).read_text("utf-8"))
        if value["format"] != FORMAT:
            return set()
        listed = {str(path) for path in value["files"]}
    except (OSError, ValueError, KeyError, TypeError):
        return set()
    return {*filter(_is_plain_relative, listed), MANIFEST}


def _is_plain_relative(name: str) -> bool:
    """Имя не выводит из папки. Без `resolve`: ссылку на месте файла увидит `refuse_links`."""
    path = Path(name)
    return bool(path.parts) and not path.anchor and ".." not in path.parts


def _remove_empty(root: Path, folder: Path) -> None:
    while folder != root and folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
        folder = folder.parent
