"""Логика инструментов MCP без транспорта (спецификация `mcp-service`).

Каждый публичный метод `Kd2Service` — один инструмент: принимает простые значения, возвращает
словарь, пригодный для JSON, и бросает `Kd2Error` при отказе.
Ответы компактные: списки — постранично (`offset`, `limit`, `has_more`), XML правил целиком
не возвращается, тексты обработчиков обрезаются.

Пути. Агент передаёт пути так, как видит их на своей машине (`D:\\Repos\\bp\\…`); в контейнере
исходники смонтированы в другое место. `PathMap` переводит путь агента в локальный и обратно
(переменная `KD2_PATH_MAP`: `D:\\Repos\\bp=/projects/bp;…`). Пишется только в рабочую папку.
"""

from kd_rules_mcp.service.base import ServiceBase
from kd_rules_mcp.service.checks import ChecksMixin
from kd_rules_mcp.service.ed_pair import EdPairMixin
from kd_rules_mcp.service.ed_trace import EdTraceMixin
from kd_rules_mcp.service.ed_writer import EdWriterMixin
from kd_rules_mcp.service.exchanges import ExchangesMixin
from kd_rules_mcp.service.file_links import FileLinksMixin
from kd_rules_mcp.service.generate import GenerateMixin
from kd_rules_mcp.service.live import LiveMixin
from kd_rules_mcp.service.live_compare import LiveCompareMixin
from kd_rules_mcp.service.live_format import LiveFormatMixin
from kd_rules_mcp.service.matching import MatchingMixin
from kd_rules_mcp.service.paths import PathMap, Settings
from kd_rules_mcp.service.reference import ReferenceMixin
from kd_rules_mcp.service.registration_retarget import RegistrationRetargetMixin
from kd_rules_mcp.service.review import ReviewMixin
from kd_rules_mcp.service.rules import RulesMixin
from kd_rules_mcp.service.structures import StructuresMixin
from kd_rules_mcp.service.upgrade import UpgradeMixin
from kd_rules_mcp.service.workspace_list import WorkspaceListMixin

__all__ = ["Kd2Service", "PathMap", "Settings"]


class Kd2Service(
    FileLinksMixin,
    WorkspaceListMixin,
    LiveFormatMixin,
    LiveCompareMixin,
    LiveMixin,
    ExchangesMixin,
    ReviewMixin,
    ReferenceMixin,
    EdPairMixin,
    EdTraceMixin,
    EdWriterMixin,
    RegistrationRetargetMixin,
    StructuresMixin,
    MatchingMixin,
    RulesMixin,
    ChecksMixin,
    UpgradeMixin,
    GenerateMixin,
    ServiceBase,
):
    """Состояние сервера: кэш структур, рабочая папка с открытыми проектами правил."""
