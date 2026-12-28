"""Сервер MCP через клиент MCP (спецификация `mcp-service`): каждый инструмент вызывается."""

import hashlib
import json
import logging
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2 as httpx
import pytest
from mcp import Client

from kd_rules_mcp.authoring.candidates import Candidate, NearestValue, nearest_values
from kd_rules_mcp.errors import DuplicateRuleError, Kd2Error, RuleNotFoundError
from kd_rules_mcp.kd2.model import ExchangeRules
from kd_rules_mcp.kd2.rules_io import load_registration_rules
from kd_rules_mcp.server import (
    DESTRUCTIVE_TOOLS,
    READ_ONLY_HIDDEN,
    TOOL_EFFECTS,
    create_app,
    create_server,
)
from kd_rules_mcp.service import Kd2Service, PathMap, Settings
from tests.sqlite_structure import StructureBuilder
from tests.test_authoring_candidates import _composition_props
from tests.test_ed_authoring_handlers import HANDLERS
from tests.test_service_ed_authoring import handler_setup
from tests.test_service_ed_authoring import setup as setup
from tests.test_service_registration_retarget import add_boolean_field, deletion_setup, single_leaf
from tests.test_service_registration_retarget import setup as registration_setup

DATA = Path(__file__).parent / "data"
DUMP = DATA / "xmldump" / "main"

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def service(tmp_path: Path) -> Kd2Service:
    return Kd2Service(Settings(cache_dir=tmp_path / "cache", workspace=tmp_path / "workspace"))


async def _call(client: Client, tool: str, /, **arguments: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    assert not result.is_error, f"{tool}: {result.content}"
    assert result.structured_content is not None, tool
    return result.structured_content


async def _error(client: Client, tool: str, /, **arguments: Any) -> dict[str, Any]:
    result = await client.call_tool(tool, arguments)
    assert result.is_error, tool
    text = "".join(getattr(item, "text", "") for item in result.content)
    # SDK добавляет «Error executing tool <имя>: » перед текстом ошибки.
    return json.loads(text[text.index("{") :])


async def test_registration_retarget_tool(tmp_path: Path) -> None:
    service, arguments = registration_setup(tmp_path)
    async with Client(create_server(service)) as client:
        preview = await _call(client, "registration_retarget", **arguments)
        assert preview["counts"]["renamed_leaves"] == 2
        assert not Path(preview["output_path"]).exists()
        stale = await _error(client, "registration_retarget", **(arguments | {"mode": "write"}))
        assert stale["code"] == "registration.stale"
        written = await _call(
            client,
            "registration_retarget",
            **(
                arguments
                | {
                    "mode": "write",
                    "expected_preview_hash": preview["preview_hash"],
                    "acknowledged_notices": preview["required_acknowledgements"],
                }
            ),
        )
        assert written["status"] == "written"
        invalid = await _error(
            client, "registration_retarget", **(arguments | {"structure_id": []})
        )
        assert invalid["code"] == "invalid_argument"
        unsafe = arguments | {"structure_id": None, "own_attributes": None, "extension": None}
        blocked = await _call(client, "registration_retarget", **unsafe)
        assert blocked["status"] == "blocked"
        rejected = await _error(
            client,
            "registration_retarget",
            **(unsafe | {"mode": "write", "expected_preview_hash": blocked["preview_hash"]}),
        )
        assert rejected["code"] == "registration.missing_attribute"
        assert rejected["failures"][0]["address"]


async def test_registration_retarget_value_decision_tool(tmp_path: Path) -> None:
    service, arguments = registration_setup(tmp_path)
    add_boolean_field(service, tmp_path)
    single_leaf(service, arguments, "OldFlag", "Булево")
    arguments["node_properties"] = {"OldFlag": {"name": "FlagB", "value": False}}
    async with Client(create_server(service)) as client:
        preview = await _call(client, "registration_retarget", **arguments)
        assert preview["counts"]["replaced_leaves"] == 1
        assert preview["changes"]["total"] == 1
        written = await _call(
            client,
            "registration_retarget",
            **(
                arguments
                | {
                    "mode": "write",
                    "expected_preview_hash": preview["preview_hash"],
                    "acknowledged_notices": preview["required_acknowledgements"],
                }
            ),
        )
        document = load_registration_rules(
            Path(written["output_path"]) / "registration/RegistrationRules.xml"
        )
        tree = document.rules()[0].child("ОтборПоСвойствамПланаОбмена")
        assert tree is not None
        assert tree.items[0].get("СвойствоПланаОбмена") == "FlagB"
        assert tree.items[0].get("СвойствоОбъекта") == "false"


async def test_registration_retarget_deletion_filter_tool(tmp_path: Path) -> None:
    service, arguments = deletion_setup(tmp_path)
    async with Client(create_server(service)) as client:
        preview = await _call(client, "registration_retarget", **arguments)
        assert preview["deletion_mark_filter"]["added"] == 2
        error = await _error(
            client,
            "registration_retarget",
            **(
                arguments
                | {
                    "mode": "write",
                    "expected_preview_hash": preview["preview_hash"],
                }
            ),
        )
        assert error["code"] == "registration.ack_required"
        written = await _call(
            client,
            "registration_retarget",
            **(
                arguments
                | {
                    "mode": "write",
                    "expected_preview_hash": preview["preview_hash"],
                    "acknowledged_notices": preview["required_acknowledgements"],
                }
            ),
        )
        assert written["status"] == "written"


EXPECTED_TOOLS = {
    "live_base_check",
    "live_status",
    "live_format_support",
    "live_data_compare",
    "live_rules_dump",
    "live_rules_check",
    "live_registration_check",
    "live_rules_install",
    "live_nodes_setup",
    "live_exchange_run",
    "ed_authoring_candidates",
    "ed_authoring_build",
    "ed_create",
    "ed_migration_draft",
    "ed_apply",
    "ed_schema_open",
    "ed_schema_types",
    "ed_schema_type",
    "ed_schema_close",
    "ed_routes",
    "ed_route_compare",
    "ed_pair_validate",
    "ed_trace",
    "ed_open",
    "ed_overview",
    "ed_list",
    "ed_get",
    "ed_locate",
    "ed_validate",
    "ed_close",
    "project_list",
    "project_exchanges",
    "structure_load_project",
    "structure_list",
    "structure_load_xml",
    "structure_load_md83exp",
    "structure_objects",
    "structure_object",
    "structure_values",
    "structure_plan_content",
    "structure_compare",
    "match_objects",
    "match_properties",
    "match_values",
    "rules_open",
    "rules_create",
    "rules_projects",
    "workspace_list",
    "rules_overview",
    "rules_list",
    "rules_get",
    "rules_save",
    "rules_close",
    "rules_pack",
    "rule_create",
    "rule_update",
    "rule_update_many",
    "rule_delete",
    "pko_create_from_candidates",
    "pko_create_many",
    "rules_validate",
    "rules_diff",
    "rules_upgrade_check",
    "handlers_export",
    "handlers_extension_build",
    "handlers_locate",
    "rules_trace",
    "handlers_queries",
    "handlers_search",
    "handlers_read",
    "handlers_context",
    "reference_get",
    "reference_search",
    "registration_build",
    "registration_retarget",
    "correspondent_draft",
    "download_link",
    "upload_link",
}


@pytest.mark.anyio
async def test_ed_layer_parameters_and_responses(service: Kd2Service, monkeypatch) -> None:
    from kd_rules_mcp.service import ed_routes as routes_service
    from tests import session_inputs

    assert session_inputs._orig_read_routes is not None
    monkeypatch.setattr(routes_service, "read_routes", session_inputs._orig_read_routes)
    root = DATA / "ed/layers"
    async with Client(create_server(service)) as client:
        opened = await _call(
            client,
            "ed_open",
            path=str((root / "base/CommonModules/МенеджерДемо/Ext/Module.bsl").resolve()),
            configuration_path=str((root / "base").resolve()),
            extensions=[str((root / "b").resolve())],
        )
        ident = opened["project_id"]
        assert opened["composition_status"] == "complete"
        listed = await _call(client, "ed_list", project_id=ident, kind="hook", limit=1)
        hook = listed["items"][0]
        result = await _call(
            client, "ed_get", project_id=ident, address=hook["address"], direction="send"
        )
        assert result["kind"] == "hook"
        located = await _call(
            client, "ed_locate", project_id=ident, file_id=hook["file_id"], line=hook["line_start"]
        )
        assert located["matches"]["items"][0]["kind"] == "hook"
        report = await _call(client, "ed_validate", project_id=ident, direction=None)
        assert len(report["composition"]["contexts"]) == 2
        error = await _error(client, "ed_open", extensions=[])
        assert error["code"] == "invalid_argument"


async def test_ed_tools(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        opened = await _call(client, "ed_open", path=str((DATA / "ed/manager_v2.bsl").resolve()))
        project = opened["project_id"]
        overview = await _call(client, "ed_overview", project_id=project)
        assert overview["counts"]["pks"] == 4
        listed = await _call(client, "ed_list", project_id=project, kind="pks", limit=1)
        assert listed["total"] == 4 and len(listed["items"]) == 1
        handlers = await _call(client, "ed_list", project_id=project, kind="handler")
        name = handlers["items"][0]["name"]
        filtered = await _call(
            client, "ed_list", project_id=project, kind="handler", name_filter=name
        )
        assert filtered["total"] == 1 and filtered["items"][0]["name"] == name
        assert await _call(
            client, "ed_get", project_id=project, address="Код/" + name, include_text=True
        ) == await _call(
            client, "ed_get", project_id=project, address="Обработчик/" + name, include_text=True
        )
        result = await _call(client, "ed_get", project_id=project, address="ПКО/Товар")
        assert result["kind"] == "pko" and "text" not in result
        located = await _call(client, "ed_locate", project_id=project, line=1)
        assert located["classification"] == "trivia"
        report = await _call(client, "ed_validate", project_id=project)
        assert report["summary"]["skipped"] >= 1
        assert report["skipped"]["by_check"].get("ed.schema", 0) >= 1
        assert "reason" not in report["skipped"]
        error = await _error(client, "ed_validate", project_id="missing")
        assert error["code"] == "project_not_found"

        error = await _error(client, "ed_validate", project_id=project, level="нет")
        assert error["code"] == "invalid_argument"
        error = await _error(client, "ed_get", project_id=project, address="ПКО/Нет")
        assert error["code"] == "rule_not_found"
        error = await _error(client, "ed_open", path=str(DATA / "ed/missing.bsl"))
        assert error["code"] == "ed_read_error"
        error = await _error(client, "ed_list", project_id=project, kind="invalid")
        assert error["code"] == "invalid_argument"
        closed = await _call(client, "ed_close", project_id=project)
        assert closed["closed"] is True
        error = await _error(client, "ed_overview", project_id=project)
        assert error["code"] == "project_not_found"


async def test_ed_authoring_tools(setup):
    service, args, _ = setup
    target = args["operations"][0]["target"] | {
        "project": args["project"],
        "configuration": args["configuration"],
    }
    async with Client(create_server(service)) as client:
        candidates = await _call(
            client, "ed_authoring_candidates", target=target, kind="format", limit=1
        )
        assert candidates["items"] and candidates["auto"] is False
        result = await client.call_tool("ed_authoring_build", args)
        assert not result.is_error and result.structured_content is not None
        preview = result.structured_content
        page_keys = ("items", "offset", "limit", "total", "has_more", "next_offset")
        page = {key: preview[key] for key in page_keys}
        assert len(json.dumps(page, ensure_ascii=False, indent=2).encode()) <= 4096
        assert len(preview["items"]) > 1
        assert json.loads("".join(getattr(item, "text", "") for item in result.content)) == preview
        assert preview["status"] == "ready"
        issues = await _call(
            client,
            "ed_authoring_build",
            **args,
            section="issues_after",
            level="предупреждение",
            check_prefix="ed.",
            address_prefix="пко",
        )
        assert issues["section"] == "issues_after"
        assert issues["validation"] == preview["validation"]
        error = await _error(client, "ed_authoring_build", **args, mode="write")
        assert error["code"] == "ed_authoring_stale"
        written = await _call(
            client,
            "ed_authoring_build",
            **args,
            mode="write",
            expected_preview_hash=preview["build_hash"],
            acknowledged_notices=preview["required_acknowledgements"],
        )
        assert written["status"] == "written"


@pytest.mark.parametrize(
    "scenario", ["set-send", "preserve-receive", "algorithmic-send", "algorithmic-receive-refused"]
)
async def test_ed_authoring_handler_operations_tools(setup, scenario):
    fixture = json.loads((HANDLERS / "dto" / (scenario + ".json")).read_text("utf-8"))
    current, _ = handler_setup(setup, fixture)
    service, args, _ = current
    async with Client(create_server(service)) as client:
        if "expected_failure" in fixture:
            error = await _error(client, "ed_authoring_build", **args)
            assert error["code"] == "ed_authoring_precondition"
            assert fixture["expected_failure"] in {f["id"] for f in error["failures"]}
            return
        viewed = await _call(client, "ed_authoring_build", **args)
        assert viewed["summary"]["handlers"] == 1
        assert viewed["summary"]["layer"]["certain"]
        assert '"body":' not in json.dumps(viewed)
        page = await _call(client, "ed_authoring_build", **args, section="operations", limit=1)
        assert len(page["items"]) == 1
        if page["has_more"]:
            following = await _call(
                client,
                "ed_authoring_build",
                **args,
                section="operations",
                offset=page["next_offset"],
                limit=1,
            )
            assert following["items"][0]["operation_id"] != page["items"][0]["operation_id"]
        error = await _error(
            client,
            "ed_authoring_build",
            **args,
            mode="write",
            expected_preview_hash=viewed["build_hash"],
        )
        assert error["code"] == "ed_authoring_ack_required"
        write_args = dict(
            mode="write",
            expected_preview_hash=viewed["build_hash"],
            acknowledged_notices=viewed["required_acknowledgements"],
        )
        assert (await _call(client, "ed_authoring_build", **args, **write_args))[
            "status"
        ] == "written"
        assert (await _call(client, "ed_authoring_build", **args, **write_args))[
            "status"
        ] == "unchanged"
        bad = [args["operations"][0] | {"kind": "unknown"}]
        error = await _error(client, "ed_authoring_build", **(args | {"operations": bad}))
        assert error["code"] == "invalid_argument"


async def test_ed_schema_tools(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        opened = await _call(
            client,
            "ed_schema_open",
            format_version="1.2",
            path=str((DATA / "ed/schema/base.bin").resolve()),
        )
        ident = opened["schema_id"]
        listed = await _call(client, "ed_schema_types", schema_id=ident, limit=1)
        assert len(listed["items"]) == 1 and listed["has_more"]
        detail = await _call(client, "ed_schema_type", schema_id=ident, qname="{urn:test:base}Item")
        assert detail["properties"]["total"] > 0
        assert "origin" not in detail and "origin_graph" not in detail
        detail = await _call(
            client,
            "ed_schema_type",
            schema_id=ident,
            qname="{urn:test:base}Item",
            include_origin=True,
        )
        assert detail["origin"] and detail["origin_graph"]
        failure = await _error(
            client, "ed_schema_type", schema_id=ident, qname="{urn:test:base}Missing"
        )
        assert failure["code"] == "ed_schema_type_not_found"
        assert (await _call(client, "ed_schema_close", schema_id=ident))["closed"]
        assert not (await _call(client, "ed_schema_close", schema_id=ident))["closed"]


async def test_ed_validate_profile_tools(service: Kd2Service, tmp_path) -> None:
    from tests.test_ed_profile import BASE, document

    path = tmp_path / "profile.bsl"
    path.write_text(document(BASE).files[0].text, encoding="utf-8")
    async with Client(create_server(service)) as client:
        project = (await _call(client, "ed_open", path=str(path)))["project_id"]
        schema = (
            await _call(
                client,
                "ed_schema_open",
                format_version="1.2",
                path=str((DATA / "ed/schema/validation.bin").resolve()),
            )
        )["schema_id"]
        structure = (
            await _call(
                client,
                "structure_load_md83exp",
                structure_id="synthetic",
                path=str((DATA / "ed/schema/structure.xml").resolve()),
            )
        )["structure_id"]
        report = await _call(
            client,
            "ed_validate",
            project_id=project,
            schema_id=schema,
            structure_id=structure,
            direction="both",
        )
        assert report["profile"]["direction"] == "both"
        assert report["coverage"]["checked"] > 0 and not report["issues"]["items"]
        for parameter, value, code in [
            ("schema_id", "missing", "ed_schema_not_found"),
            ("structure_id", "missing", "structure_not_found"),
            ("direction", "other", "invalid_argument"),
            ("direction", "send", "invalid_argument"),
            ("direction", "receive", "invalid_argument"),
        ]:
            failure = await _error(client, "ed_validate", project_id=project, **{parameter: value})
            assert failure["code"] == code


async def test_rules_open_schema_has_private(service: Kd2Service) -> None:
    """Параметр private виден в схеме rules_open и не обязателен."""
    async with Client(create_server(service)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    private = tools["rules_open"].input_schema["properties"]["private"]
    assert private["type"] == "boolean"
    assert private["default"] is False
    assert private.get("description")
    assert "private" not in tools["rules_open"].input_schema.get("required", [])


async def test_tool_annotations_from_effects(service: Kd2Service) -> None:
    """Аннотации MCP выведены из меток эффекта и DESTRUCTIVE_TOOLS (tool-annotations, Р1, Р2)."""
    async with Client(create_server(service)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    for name, tool in tools.items():
        hints = tool.annotations
        assert hints is not None, name
        effect, _ = TOOL_EFFECTS[name]
        assert hints.read_only_hint is (effect == "read"), name
        assert hints.open_world_hint is name.startswith("live_"), name
        if effect == "read":
            assert hints.destructive_hint is None, name
        else:
            assert hints.destructive_hint is (name in DESTRUCTIVE_TOOLS), name
    rules_get = tools["rules_get"]
    assert rules_get.annotations is not None and rules_get.annotations.read_only_hint is True
    assert (rules_get.description or "").startswith("[read]")
    for name, destructive in (("rule_create", False), ("rule_delete", True), ("rules_save", True)):
        hints = tools[name].annotations
        assert hints is not None and hints.read_only_hint is False
        assert hints.destructive_hint is destructive, name
    install = tools["live_rules_install"].annotations
    status = tools["live_status"].annotations
    assert install is not None and install.destructive_hint and install.open_world_hint
    assert status is not None and status.open_world_hint and status.destructive_hint is False


def test_destructive_tools_are_known_writers() -> None:
    """Каждое имя DESTRUCTIVE_TOOLS — инструмент из TOOL_EFFECTS с меткой записи."""
    for name in DESTRUCTIVE_TOOLS:
        assert name in TOOL_EFFECTS, name
        assert TOOL_EFFECTS[name][0] != "read", name


async def test_disable_tools_by_mask(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """KD2_DISABLE_TOOLS снимает инструменты по маскам; маска без совпадений — предупреждение."""
    settings = Settings.from_env(
        {
            "KD2_CACHE_DIR": str(tmp_path / "cache"),
            "KD2_WORKSPACE": str(tmp_path / "workspace"),
            "KD2_PROJECTS_FILE": str(tmp_path / "projects.yaml"),
            "KD2_DISABLE_TOOLS": " ed_*, live_rules_install ,kd3_*",
        }
    )
    assert settings.disabled_tools == ("ed_*", "live_rules_install", "kd3_*")
    with caplog.at_level(logging.WARNING, logger="kd_rules_mcp"):
        server = create_server(Kd2Service(settings))
    assert "kd3_*" in caplog.text
    async with Client(server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert not {name for name in names if name.startswith("ed_")}
        assert "live_rules_install" not in names
        assert {"rules_get", "live_status", "download_link"} <= names
        result = await client.call_tool("ed_open", {"path": "x"})
        assert result.is_error
    full = {
        tool.name
        for tool in create_server(
            Kd2Service(Settings(cache_dir=tmp_path / "c2", workspace=tmp_path / "w2"))
        )._tool_manager.list_tools()
    }
    assert len(full) == len(TOOL_EFFECTS)


async def test_read_only_hides_project_and_sandbox_writers(tmp_path: Path) -> None:
    """KD2_READ_ONLY: нет инструментов с эффектом project/sandbox, чтение и снимки остаются."""
    settings = Settings.from_env(
        {
            "KD2_CACHE_DIR": str(tmp_path / "cache"),
            "KD2_WORKSPACE": str(tmp_path / "workspace"),
            "KD2_PROJECTS_FILE": str(tmp_path / "projects.yaml"),
            "KD2_READ_ONLY": " True ",
        }
    )
    assert settings.read_only
    async with Client(create_server(Kd2Service(settings))) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        hidden = {name for name, (effect, _) in TOOL_EFFECTS.items() if effect in READ_ONLY_HIDDEN}
        assert {"rules_save", "rules_pack", "live_rules_install", "ed_authoring_build"} <= hidden
        assert not names & hidden
        # Правила открываются снимком в рабочей папке — без этого поддержке нечего читать.
        assert {"rules_open", "rules_get", "rules_validate", "ed_open", "live_status"} <= names
        assert names | hidden == set(TOOL_EFFECTS)
        result = await client.call_tool("rules_save", {"project_id": "x"})
        assert result.is_error


@pytest.mark.parametrize(
    ("raw", "expected"), [("", False), ("0", False), ("no", False), ("1", True), ("YES", True)]
)
def test_read_only_flag_values(tmp_path: Path, raw: str, expected: bool) -> None:
    """Понятные значения KD2_READ_ONLY; опечатка — отказ запуска, а не молчаливая запись."""
    env = {"KD2_CACHE_DIR": str(tmp_path / "c"), "KD2_WORKSPACE": str(tmp_path / "w")}
    assert Settings.from_env({**env, "KD2_READ_ONLY": raw}).read_only is expected
    with pytest.raises(Kd2Error, match="KD2_READ_ONLY"):
        Settings.from_env({**env, "KD2_READ_ONLY": "on-ish"})


async def test_pro_only_in_read_rule_kind_schema(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    edits = "Kind: pko, pks, pks_group, pkz, pvd, pod, algorithm, query, parameter, conversion"
    for name in ("rule_create", "rule_update", "rule_delete"):
        assert tools[name].input_schema["properties"]["kind"]["description"] == edits
    assert tools["rules_get"].input_schema["properties"]["kind"]["description"] == edits + ", pro"
    assert tools["match_objects"].input_schema["properties"]["confidence"]["description"] == (
        "Confidence: точно, синоним КД, по синониму, по составу, нет пары"
    )
    assert tools["match_properties"].input_schema["properties"]["confidence"]["description"] == (
        "Confidence: точно, синоним КД, по синониму, нет пары"
    )


async def test_match_objects_composition(service: Kd2Service, monkeypatch) -> None:
    for structure, renamed, extra in (
        ("source", "Контрагенты", ()),
        ("target", "Партнеры", ("Сайт",)),
    ):
        builder = StructureBuilder(service.store.path(structure))
        builder.add("Справочник", "Точно")
        builder.add(
            "Справочник",
            renamed,
            _composition_props("ИНН", "КПП", "ОГРН", "Адрес", "Телефон", "ВидКонтрагента", *extra),
        )
        builder.conn.commit()
        builder.conn.close()
    arguments = {"source_structure": "source", "target_structure": "target"}
    async with Client(create_server(service)) as client:
        result = await _call(client, "match_objects", **arguments, confidence="по составу")
        assert result["by_composition"] == {"pairs": 1, "ambiguous": 0}
        assert result["total"] == 1
        [row] = result["items"]
        assert row["confidence"] == "по составу" and row["auto"] is False
        assert row["source"] == "Справочник.Контрагенты"
        assert row["target"] == "Справочник.Партнеры"
        assert row["share"] == 0.86 and row["common"] == 6
        filtered = await _call(client, "match_objects", **arguments, text="нет такого")
        assert filtered["items"] == [] and filtered["total"] == 0
        assert filtered["by_composition"] == result["by_composition"]
        page = await _call(client, "match_objects", **arguments, limit=1)
        assert page["total"] == 2 and page["has_more"] is True
        assert page["by_composition"] == result["by_composition"]
        # Пара «по составу» не числится «нет пары» и при фильтре этого класса.
        unmatched = await _call(client, "match_objects", **arguments, confidence="нет пары")
        assert unmatched["items"] == [] and unmatched["total"] == 0
        assert unmatched["by_composition"] == result["by_composition"]
        properties = await _error(
            client,
            "match_properties",
            **arguments,
            source_object="Справочник.Контрагенты",
            target_object="Справочник.Партнеры",
            confidence="по составу",
        )
        assert properties["code"] == "invalid_argument"
        assert "match_objects" in properties["message"]

        def unexpected_composition(*args, **kwargs):
            pytest.fail("Состав не должен считаться при другом фильтре confidence")

        monkeypatch.setattr(
            "kd_rules_mcp.authoring.candidates._composition", unexpected_composition
        )
        exact = await _call(client, "match_objects", **arguments, confidence="точно")
        assert "by_composition" not in exact
        assert exact["total"] == 1 and exact["items"][0]["confidence"] == "точно"
        assert "share" not in exact["items"][0] and "common" not in exact["items"][0]
        error = await _error(client, "match_objects", **arguments, confidence="неизвестно")
        assert error["code"] == "invalid_argument"


async def test_tools_have_descriptions_and_parameter_schemas(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        tools = (await client.list_tools()).tools
    assert {tool.name for tool in tools} == EXPECTED_TOOLS
    for tool in tools:
        assert tool.description, tool.name
        properties = tool.input_schema.get("properties", {})
        for name, schema in properties.items():
            # offset/limit страницы описаны в INSTRUCTIONS один раз (бюджет схем, agent-ux Р1).
            if name in {"offset", "limit"}:
                assert schema.get("type") == "integer", f"{tool.name}.{name}"
                continue
            assert schema.get("description"), f"{tool.name}.{name} без описания"


async def test_structure_tools(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        loaded = await _call(
            client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP)
        )
        assert loaded["reused"] is False and loaded["counts"]["objects"] > 0
        again = await _call(
            client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP)
        )
        assert again["reused"] is True
        forced = await _call(
            client,
            "structure_load_xml",
            structure_id="dump",
            configuration_path=str(DUMP),
            force=True,
        )
        assert forced["reused"] is False
        listed = await _call(client, "structure_list")
        assert [item["structure_id"] for item in listed["structures"]] == ["dump"]
        assert listed["structures"][0]["extensions"] == []
        objects = await _call(client, "structure_objects", structure_id="dump", kind="Справочник")
        assert "Справочник.Контрагенты" in [item["name"] for item in objects["items"]]
        described = await _call(
            client, "structure_object", structure_id="dump", name="Справочник.Контрагенты", limit=5
        )
        assert described["properties"]["limit"] == 5
        values = await _call(
            client, "structure_values", structure_id="dump", name="Перечисление.Виды"
        )
        assert values["total"] > 0
        content = await _call(
            client, "structure_plan_content", structure_id="dump", exchange_plan="ПланОбмена.Обмен"
        )
        assert content["total"] > 0
        diff = await _call(client, "structure_compare", old_structure="dump", new_structure="dump")
        assert set(diff["counts"].values()) == {0}
        matched = await _call(
            client, "match_objects", source_structure="dump", target_structure="dump", limit=200
        )
        assert {item["confidence"] for item in matched["items"]} == {"точно"}
        assert all(isinstance(item["source"], str) for item in matched["items"])
        filtered = await _call(
            client,
            "match_objects",
            source_structure="dump",
            target_structure="dump",
            text="контраг",
        )
        assert [item["target"] for item in filtered["items"]] == ["Справочник.Контрагенты"]
        properties = await _call(
            client,
            "match_properties",
            source_structure="dump",
            target_structure="dump",
            source_object="Справочник.Контрагенты",
            target_object="Справочник.Контрагенты",
        )
        assert properties["total"] > 0
        enum_values = await _call(
            client,
            "match_values",
            source_structure="dump",
            target_structure="dump",
            source_object="Перечисление.Виды",
            target_object="Перечисление.Виды",
        )
        assert enum_values["total"] == values["total"]


async def test_md83exp_load(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        loaded = await _call(
            client,
            "structure_load_md83exp",
            structure_id="small",
            path=str(DATA / "md83exp_small.xml"),
        )
    assert loaded["counts"]["objects"] > 0


async def test_rules_project_modified_tracks_edits_and_save(service: Kd2Service) -> None:
    """`modified` ложен после открытия и сохранения и истинен после правки."""
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        project = opened["project_id"]
        listed = await _call(client, "rules_projects")
        assert listed["projects"][0]["modified"] is False
        await _call(
            client,
            "rule_update",
            project_id=project,
            kind="pko",
            key="Организации",
            fields={"Наименование": "Организации (правка)"},
        )
        assert (await _call(client, "rules_projects"))["projects"][0]["modified"] is True
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is True
        await _call(client, "rules_save", project_id=project, path="out/rules.xml")
        assert (await _call(client, "rules_projects"))["projects"][0]["modified"] is False
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is False


async def test_rules_tools(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        opened = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        project = opened["project_id"]
        assert opened["kind"] == "exchange" and opened["counts"]["pko"] > 0
        assert (await _call(client, "rules_projects"))["projects"][0]["project_id"] == project
        overview = await _call(client, "rules_overview", project_id=project)
        assert overview["source"] == "БП"
        listed = await _call(client, "rules_list", project_id=project, section="pko")
        assert "Организации" in [row["code"] for row in listed["items"]]
        rule = await _call(client, "rules_get", project_id=project, kind="pko", key="Организации")
        assert rule["fields"]["Источник"] == "СправочникСсылка.Организации"

        updated = await _call(
            client,
            "rule_update",
            project_id=project,
            kind="pko",
            key="Организации",
            fields={"Наименование": "Организации (правка)"},
        )
        assert updated["address"] == "ПКО «Организации»"
        await _call(
            client,
            "rule_create",
            project_id=project,
            kind="algorithm",
            key="Новый",
            fields={"Текст": "Возврат 2;"},
        )
        await _call(client, "rule_delete", project_id=project, kind="algorithm", key="Новый")

        validated = await _call(client, "rules_validate", project_id=project)
        assert "summary" in validated and validated["issues"]["offset"] == 0
        exported = await _call(client, "handlers_export", project_id=project, folder="bsl")
        assert exported["count"] > 0
        assert exported["removed"] == 0
        first = exported["files"][0]["file"]
        located = await _call(
            client, "handlers_locate", project_id=project, file_name=first, line=1
        )
        assert located["found"] is False  # строка 1 — объявление переменной модуля

        draft = await _call(
            client, "correspondent_draft", project_id=project, codes=["Организации"]
        )
        assert draft["draft"] is True and draft["project_id"] != project
        saved = await _call(client, "rules_save", project_id=project, path="out/rules.xml")
        assert Path(saved["path"]).is_file()
        assert saved["counts"]["pko"] == opened["counts"]["pko"]
        assert "Правило" not in json.dumps(saved, ensure_ascii=False)

        created = await _call(
            client, "rules_create", source_structure="dump", target_structure="dump"
        )
        new_project = created["project_id"]
        pko = await _call(
            client,
            "pko_create_from_candidates",
            project_id=new_project,
            code="Контрагенты",
            source_structure="dump",
            target_structure="dump",
            source_object="Справочник.Контрагенты",
            target_object="Справочник.Контрагенты",
        )
        assert pko["address"] == "ПКО «Контрагенты»"
        registration = await _call(
            client,
            "registration_build",
            structure_id="dump",
            exchange_plan="Обмен",
            objects=[{"metadata_name": "Справочник.Контрагенты"}],
        )
        assert registration["kind"] == "registration"
        assert registration["counts"]["registration_rules"] == 1
        rejected = await _error(
            client,
            "registration_build",
            structure_id="dump",
            exchange_plan="Обмен",
            objects=[
                {
                    "metadata_name": "Справочник.Контрагенты",
                    "plan_filters": [
                        {"operator": "НЕ", "items": [{"plan_property": "ДатаНачала"}]}
                    ],
                }
            ],
        )
        assert rejected["code"] == "invalid_argument"
        assert "ИЛИ" in rejected["message"]


async def test_unknown_structure_lists_loaded(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        error = await _error(client, "structure_objects", structure_id="missing")
    assert error["code"] == "structure_not_found"
    assert error["structures"] == ["dump"]


async def test_rule_create_unknown_source_lists_loaded_and_opens_once(
    service: Kd2Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Неизвестный source_structure — structure_not_found со списком загруженных.

    Известная структура открывается один раз.
    """
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        opened = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        error = await _error(
            client,
            "rule_create",
            project_id=opened["project_id"],
            kind="pko",
            key="НетСтруктуры",
            source_structure="missing",
        )
        assert error["code"] == "structure_not_found"
        assert error["structures"] == ["dump"]
        assert "dump" in error["message"]

        opens: list[str] = []
        real_open = service.store.open

        def counting_open(structure_id: str):
            opens.append(structure_id)
            return real_open(structure_id)

        monkeypatch.setattr(service.store, "open", counting_open)
        created = await _call(
            client,
            "rule_create",
            project_id=opened["project_id"],
            kind="pko",
            key="ОдноОткрытие",
            source_structure="dump",
        )
    assert created["address"] == "ПКО «ОдноОткрытие»"
    assert opens == ["dump"]


async def test_missing_object_has_suggestions(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        error = await _error(
            client, "structure_object", structure_id="dump", name="Справочник.Контрагент"
        )
    assert error["code"] == "object_not_found"
    assert "Справочник.Контрагенты" in error["suggestions"]


async def test_write_into_project_is_rejected(service: Kd2Service, tmp_path: Path) -> None:
    project_dir = tmp_path / "Проект"
    project_dir.mkdir()
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        target = project_dir / "Template.txt"
        error = await _error(
            client, "rules_save", project_id=opened["project_id"], path=str(target)
        )
        assert error["code"] == "path_outside_workspace"
        assert error["workspace"] == str(service.workspace.root.resolve())
        assert not target.exists()
        missing = await _error(client, "rules_overview", project_id="99")
        assert missing["code"] == "project_not_found"


async def test_path_map_translates_agent_paths(tmp_path: Path) -> None:
    mounted = tmp_path / "projects"
    shutil.copytree(DATA, mounted / "data")
    workspace = tmp_path / "ws"
    path_map = PathMap.parse(rf"D:\Work\Проекты={mounted};D:\Work\Проекты\КД\workspace={workspace}")
    service = Kd2Service(
        Settings(cache_dir=tmp_path / "cache", workspace=workspace, path_map=path_map)
    )
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=r"D:\Work\проекты\data\exchange_rules.xml")
        saved = await _call(
            client,
            "rules_save",
            project_id=opened["project_id"],
            path=r"D:\Work\Проекты\КД\workspace\x.xml",
        )
        rejected = await _error(
            client,
            "rules_save",
            project_id=opened["project_id"],
            path=r"D:\Work\Проекты\data\x.xml",
        )
    assert saved["path"] == r"D:\Work\Проекты\КД\workspace\x.xml"
    assert (workspace / "x.xml").is_file()
    assert rejected["code"] == "path_outside_workspace"
    assert rejected["workspace"] == r"D:\Work\Проекты\КД\workspace"
    assert not (mounted / "data" / "x.xml").exists()


async def test_relative_backslash_folder_is_a_subdirectory(service: Kd2Service) -> None:
    """`handlers_export(folder='out\\\\handlers')` создаёт каталог `out/handlers`."""
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        exported = await _call(
            client, "handlers_export", project_id=opened["project_id"], folder="out\\handlers"
        )
    folder = Path(exported["folder"])
    root = service.workspace.root.resolve()
    assert folder.relative_to(root).parts == ("out", "handlers")
    assert "\\" not in folder.name
    assert folder.is_dir()


def _info_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "kd_rules_mcp" and record.levelno == logging.INFO
    ]


async def test_unexpected_exception_is_internal(
    service: Kd2Service, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Исключение вне Kd2Error и ValueError — JSON code internal и трассировка в логе."""

    def project_list() -> dict[str, Any]:
        raise RuntimeError("сбой")

    # Имя функции — имя инструмента: call пишет function.__name__.
    monkeypatch.setattr(service, "project_list", project_list)
    with caplog.at_level(logging.DEBUG, logger="kd_rules_mcp"):
        async with Client(create_server(service)) as client:
            error = await _error(client, "project_list")
    assert error["code"] == "internal"
    assert "сбой" in error["message"]
    errors = [
        record
        for record in caplog.records
        if record.name == "kd_rules_mcp" and record.levelno == logging.ERROR
    ]
    assert len(errors) == 1
    assert errors[0].exc_info is not None
    assert errors[0].exc_info[0] is RuntimeError
    assert "project_list" in errors[0].getMessage()


async def test_tool_calls_are_logged(service: Kd2Service, caplog: pytest.LogCaptureFixture) -> None:
    """Успех и project_not_found дают по строке INFO с именем инструмента и итогом."""
    with caplog.at_level(logging.DEBUG, logger="kd_rules_mcp"):
        async with Client(create_server(service)) as client:
            await _call(client, "structure_list")
            error = await _error(client, "rules_overview", project_id="нет")
    assert error["code"] == "project_not_found"
    messages = _info_lines(caplog)
    assert any(line.startswith("structure_list ") and line.endswith(" ok") for line in messages)
    assert any(
        line.startswith("rules_overview ") and line.endswith(" project_not_found")
        for line in messages
    )
    assert not any(
        record.name == "kd_rules_mcp" and record.levelno >= logging.ERROR
        for record in caplog.records
    )


async def test_pko_unknown_object_is_object_not_found(service: Kd2Service) -> None:
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        created = await _call(
            client, "rules_create", source_structure="dump", target_structure="dump"
        )
        error = await _error(
            client,
            "pko_create_from_candidates",
            project_id=created["project_id"],
            code="Нет",
            source_structure="dump",
            target_structure="dump",
            source_object="Справочник.Контрагент",
            target_object="Справочник.Контрагенты",
        )
    assert error["code"] == "object_not_found"
    assert "suggestions" in error
    assert "Справочник.Контрагенты" in error["suggestions"]


async def test_rule_create_puts_rule_into_group(service: Kd2Service) -> None:
    """Правило попадает в существующую группу; повтор того же кода — duplicate_rule."""
    opened = service.rules_open(str(DATA / "exchange_rules.xml"))
    project = opened["project_id"]
    created = service.rule_create(
        project,
        "pko",
        "Контрагенты",
        fields={"Наименование": "Справочник: Контрагенты"},
        group="Справочники",
    )
    assert created["address"] == "ПКО «Контрагенты»"
    listed = service.rules_list(project, "pko", None, 0, 50)
    row = next(item for item in listed["items"] if item["code"] == "Контрагенты")
    assert row["group"] == "Справочники"
    got = service.rules_get(project, "pko", "Контрагенты", "", 50)
    assert got["fields"]["Наименование"] == "Справочник: Контрагенты"
    assert got["group"] == "Справочники"
    assert got["address"] == "ПКО «Контрагенты»"
    assert got["properties"] == {"total": 0, "items": []}
    overview = service.rules_overview(project)
    assert {"path": "Справочники", "count": 3} in overview["groups"]["pko"]

    document = service.workspace.get(project).document
    assert isinstance(document, ExchangeRules)
    section = document.root.children["ПравилаКонвертацииОбъектов"]
    catalogs = next(item for item in section.items if item.is_group and item.code == "Справочники")
    assert any(item.code == "Контрагенты" and not item.is_group for item in catalogs.items)
    assert all(item.code != "Контрагенты" for item in section.items)

    with pytest.raises(DuplicateRuleError, match="Контрагенты"):
        service.rule_create(project, "pko", "Контрагенты")


async def test_rules_open_reused_and_duplicate_project_id(service: Kd2Service) -> None:
    """Повторный rules_open — reused; занятый project_id — duplicate_project."""
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        first = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        second = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        assert first["reused"] is False
        assert "source_changed" not in first
        assert second["reused"] is True
        assert second["source_changed"] is False
        assert second["project_id"] == first["project_id"]
        listed = await _call(client, "rules_projects")
        assert [item["project_id"] for item in listed["projects"]] == [first["project_id"]]

        created = await _call(
            client,
            "rules_create",
            source_structure="dump",
            target_structure="dump",
            project_id="bp-zup-new",
        )
        assert created["project_id"] == "bp-zup-new"
        error = await _error(
            client,
            "rules_create",
            source_structure="dump",
            target_structure="dump",
            project_id="bp-zup-new",
        )
        assert error["code"] == "duplicate_project"
        assert "bp-zup-new" in error["message"]
        assert first["project_id"] in error["message"]


def test_restart_restores_edits_handlers_and_close(service: Kd2Service) -> None:
    """Новый Kd2Service видит правки и карту строк; rules_close удаляет только снимок."""
    opened = service.rules_open(str(DATA / "exchange_rules.xml"))
    project_id = opened["project_id"]
    service.rule_update(project_id, "pko", "Организации", fields={"Наименование": "После снимка"})
    exported = service.handlers_export(project_id, "bsl", 50)
    file_name = exported["files"][0]["file"]
    located = service.handlers_locate(project_id, file_name, 1)
    assert located["found"] is False

    restored = Kd2Service(service.settings)
    listed = [item["project_id"] for item in restored.rules_projects()["projects"]]
    assert listed == [project_id]
    got = restored.rules_get(project_id, "pko", "Организации", "", 20)
    assert got["fields"]["Наименование"] == "После снимка"
    assert restored.handlers_locate(project_id, file_name, 1) == located

    saved = restored.rules_save(project_id, "kept.xml", True)
    closed = restored.rules_close(project_id)
    assert closed == {"project_id": project_id, "closed": True, "snapshot_removed": True}
    assert restored.rules_projects()["projects"] == []
    assert Path(saved["path"]).is_file()
    assert not (service.settings.workspace / ".projects" / project_id).exists()


async def test_pko_create_from_candidates_requires_existing_group(service: Kd2Service) -> None:
    service.structure_load_xml("dump", str(DUMP))
    created = service.rules_create("dump", "dump")
    with pytest.raises(RuleNotFoundError, match="Группа «Справочники»"):
        service.pko_create_from_candidates(
            created["project_id"],
            "Контрагенты",
            "dump",
            "dump",
            "Справочник.Контрагенты",
            "Справочник.Контрагенты",
            None,
            group="Справочники",
        )


async def test_rules_diff_project_against_file_and_errors(service: Kd2Service) -> None:
    """Правка проекта против исходного файла; чужая сторона и разные виды — отказ."""
    source = str(DATA / "exchange_rules.xml")
    missing = r"C:\kd2-rules-missing\no.xml"
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=source)
        project = opened["project_id"]
        await _call(
            client,
            "rule_update",
            project_id=project,
            kind="pko",
            key="Организации",
            fields={"Наименование": "Организации (правка)"},
        )
        diff = await _call(client, "rules_diff", left=source, right=project)
        assert diff["left"]["path"] == source
        assert diff["right"] == {"project_id": project}
        assert diff["kind"] == "exchange"
        assert diff["ignored_fields"] == ["ДатаВремяСоздания", "Ид"]
        assert diff["summary"] == {"pko": {"added": 0, "removed": 0, "changed": 1}}
        assert diff["changes"]["total"] == 1
        change = diff["changes"]["items"][0]
        assert change["section"] == "pko"
        assert change["address"] == "ПКО «Организации»"
        assert change["change"] == "changed"
        assert change["field"] == "Наименование"
        assert change["new"] == "Организации (правка)"

        unknown = await _error(client, "rules_diff", left=missing, right=source)
        opened_missing = await _error(client, "rules_open", path=missing)
        assert unknown["code"] == opened_missing["code"]
        assert unknown["code"] in {"project_not_found", "rejected"}

        registration = await _call(client, "rules_open", path=str(DATA / "registration_rules.xml"))
        mismatch = await _error(
            client, "rules_diff", left=project, right=registration["project_id"]
        )
        assert mismatch["code"] == "rejected"
        assert "правила обмена" in mismatch["message"]
        assert "правила регистрации" in mismatch["message"]


_SIDE = {"Имя": "", "Вид": "Реквизит", "Тип": "Строка"}


def _pks_fields(name: str) -> dict[str, dict[str, str]]:
    return {
        "Источник": {**_SIDE, "Имя": name},
        "Приемник": {**_SIDE, "Имя": name},
    }


async def test_rule_update_many_sets_pks_flags(service: Kd2Service) -> None:
    """Снять НеЗамещать с ПКО и поставить его на все ПКС, кроме одного, одним вызовом."""
    source = str(DATA / "exchange_rules.xml")
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=source)
        project = opened["project_id"]
        assert opened["modified"] is False
        missing = await _error(
            client,
            "rule_update_many",
            project_id=project,
            kind="pks",
            owner="Организации",
            fields={"НеЗамещать": True},
            keys=["НетТакого"],
        )
        assert missing["code"] == "rule_not_found"
        empty = await _error(
            client,
            "rule_update_many",
            project_id=project,
            kind="pks",
            owner="Организации",
            fields={},
        )
        assert empty["code"] == "rejected"
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is False

        await _call(
            client,
            "rule_update",
            project_id=project,
            kind="pko",
            key="Организации",
            fields={"НеЗамещать": False},
        )
        await _call(
            client,
            "rule_create",
            project_id=project,
            kind="pks",
            key="КПП",
            owner="Организации",
            fields=_pks_fields("КПП"),
        )
        await _call(
            client,
            "rule_create",
            project_id=project,
            kind="pks_group",
            key="Контакты",
            owner="Организации",
            fields={
                "Источник": {"Имя": "Контакты", "Вид": "ТабличнаяЧасть"},
                "Приемник": {"Имя": "Контакты", "Вид": "ТабличнаяЧасть"},
            },
        )
        await _call(
            client,
            "rule_create",
            project_id=project,
            kind="pks",
            key="Контакты/Телефон",
            owner="Организации",
            fields=_pks_fields("Телефон"),
        )
        await _call(client, "rules_save", project_id=project, path="out/many.xml")
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is False

        updated = await _call(
            client,
            "rule_update_many",
            project_id=project,
            kind="pks",
            owner="Организации",
            fields={"НеЗамещать": True},
            except_keys=["КПП"],
        )
        assert updated["owner"] == "Организации"
        assert updated["kind"] == "pks"
        assert updated["count"] == 2
        assert updated["mode"] == "apply"
        assert updated["matched"] == 2
        assert updated["changed"] == 2
        assert [item["address"] for item in updated["updated"]] == [
            "ПКО «Организации» / ПКС ИНН",
            "ПКО «Организации» / ПКС Контакты/Телефон",
        ]
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is True

        pko = await _call(client, "rules_get", project_id=project, kind="pko", key="Организации")
        assert pko["fields"]["НеЗамещать"] is False
        inn = await _call(
            client, "rules_get", project_id=project, kind="pks", key="ИНН", owner="Организации"
        )
        phone = await _call(
            client,
            "rules_get",
            project_id=project,
            kind="pks",
            key="Контакты/Телефон",
            owner="Организации",
        )
        kept = await _call(
            client, "rules_get", project_id=project, kind="pks", key="КПП", owner="Организации"
        )
        group = await _call(
            client,
            "rules_get",
            project_id=project,
            kind="pks_group",
            key="Контакты",
            owner="Организации",
        )
        assert inn["fields"]["НеЗамещать"] is True
        assert phone["fields"]["НеЗамещать"] is True
        assert kept["fields"].get("НеЗамещать") is not True
        assert group["fields"].get("НеЗамещать") is not True


async def test_rules_diff_pages_large_result(service: Kd2Service) -> None:
    """Изменений больше страницы: total, has_more и вторая страница по offset."""
    source = str(DATA / "exchange_rules.xml")
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=source)
        project = opened["project_id"]
        await _call(
            client,
            "rule_update",
            project_id=project,
            kind="pko",
            key="Организации",
            fields={"Наименование": "Новое имя", "Комментарий": "Новый комментарий"},
        )
        first = await _call(client, "rules_diff", left=project, right=source, limit=1)
        assert first["changes"]["total"] == 2
        assert first["changes"]["has_more"] is True
        assert len(first["changes"]["items"]) == 1
        second = await _call(client, "rules_diff", left=project, right=source, limit=1, offset=1)
        assert second["changes"]["has_more"] is False
        assert second["changes"]["total"] == 2
        assert second["changes"]["items"][0]["field"] != first["changes"]["items"][0]["field"]
        assert {first["changes"]["items"][0]["field"], second["changes"]["items"][0]["field"]} == {
            "Наименование",
            "Комментарий",
        }


async def test_rules_save_errors_json(service: Kd2Service) -> None:
    """Отказ записи — JSON с code, errors и validation; acknowledge_errors виден в схеме."""
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        project = opened["project_id"]
        await _call(
            client,
            "rule_update",
            project_id=project,
            kind="conversion",
            key="",
            fields={"ПередВыгрузкойДанных": "Выполнить(Алгоритмы.НетТакого);"},
        )
        error = await _error(client, "rules_save", project_id=project, path="out/bad.xml")
        assert error["code"] == "rules_save_errors"
        assert error["message"].startswith("Правила не записаны")
        assert error["errors"]
        assert set(error["errors"][0]) == {"level", "check", "address", "message"}
        assert error["validation"]["errors"] >= 1
        assert "structures" in error["validation"]
        assert not (service.workspace.root / "out" / "bad.xml").is_file()

        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        schema = tools["rules_save"].input_schema
        acknowledge = schema["properties"]["acknowledge_errors"]
        assert acknowledge["type"] == "boolean"
        assert acknowledge["default"] is False
        assert acknowledge["description"] == "Write even if validation finds errors"
        assert "acknowledge_errors" not in schema.get("required", [])
        source = schema["properties"]["source_structure"]["description"]
        assert source.endswith("default: last rules_validate")


async def test_rule_update_many_pko_filter_preview_and_apply(service: Kd2Service) -> None:
    """Фильтр ПКО: preview не помечает проект, apply помечает; ошибки — своими кодами."""
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        created = await _call(
            client, "rules_create", source_structure="dump", target_structure="dump"
        )
        project = created["project_id"]
        await _call(
            client,
            "rule_create",
            project_id=project,
            kind="pko",
            key="Контрагенты",
            fields={
                "Источник": "СправочникСсылка.Контрагенты",
                "Приемник": "СправочникСсылка.Контрагенты",
            },
        )
        await _call(
            client,
            "rule_create",
            project_id=project,
            kind="pko",
            key="Приход",
            fields={"Источник": "ДокументСсылка.Приход", "Приемник": "ДокументСсылка.Приход"},
        )
        await _call(client, "rules_save", project_id=project, path="out/filter.xml")
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is False

        preview = await _call(
            client,
            "rule_update_many",
            project_id=project,
            kind="pko",
            fields={"Комментарий": "пачка"},
            filter={"source_kind": "Справочник"},
            mode="preview",
        )
        assert "owner" not in preview
        assert preview["mode"] == "preview"
        assert preview["matched"] == 1
        assert preview["changed"] == 1
        assert preview["count"] == 1
        assert preview["updated"][0]["changes"]["Комментарий"] == {"old": None, "new": "пачка"}
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is False
        # Страница `updated` и одна на весь ответ фраза о непереданных структурах.
        paged = await _call(
            client,
            "rule_update_many",
            project_id=project,
            kind="pko",
            fields={"Комментарий": "пачка"},
            filter={},
            mode="preview",
            limit=1,
        )
        assert (paged["matched"], len(paged["updated"]), paged["has_more"]) == (2, 1, True)
        assert len(paged["skipped"]) == 2
        assert "skipped" not in paged["updated"][0]
        untouched = await _call(
            client, "rules_get", project_id=project, kind="pko", key="Контрагенты"
        )
        assert "Комментарий" not in untouched["fields"]

        applied = await _call(
            client,
            "rule_update_many",
            project_id=project,
            kind="pko",
            fields={"Комментарий": "пачка"},
            filter={"source_kind": "Справочник"},
            mode="apply",
            expected_count=1,
        )
        assert applied["mode"] == "apply"
        assert applied["matched"] == 1
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is True
        stored = await _call(client, "rules_get", project_id=project, kind="pko", key="Контрагенты")
        assert stored["fields"]["Комментарий"] == "пачка"
        document = await _call(client, "rules_get", project_id=project, kind="pko", key="Приход")
        assert "Комментарий" not in document["fields"]

        mismatch = await _error(
            client,
            "rule_update_many",
            project_id=project,
            kind="pko",
            fields={"Комментарий": "другое"},
            filter={"source_kind": "Справочник"},
            expected_count=5,
        )
        assert mismatch["code"] == "count_mismatch"
        assert mismatch["matched"] == 1
        still = await _call(client, "rules_get", project_id=project, kind="pko", key="Контрагенты")
        assert still["fields"]["Комментарий"] == "пачка"

        invalid = await _error(
            client,
            "rule_update_many",
            project_id=project,
            kind="pko",
            fields={"Комментарий": "x"},
            filter={"nope": "Справочник"},
        )
        assert invalid["code"] == "invalid_argument"
        missing = await _error(
            client,
            "rule_update_many",
            project_id=project,
            kind="pko",
            fields={"Комментарий": "x"},
            keys=["НетТакого"],
        )
        assert missing["code"] == "rule_not_found"
        bad_mode = await _error(
            client,
            "rule_update_many",
            project_id=project,
            kind="pko",
            fields={"Комментарий": "x"},
            filter={},
            mode="later",
        )
        assert bad_mode["code"] == "invalid_argument"


async def test_pko_create_many_preview_then_apply(service: Kd2Service) -> None:
    """Справочники тестовой выгрузки: preview, страница, apply без хеша и с хешем."""
    async with Client(create_server(service)) as client:
        await _call(client, "structure_load_xml", structure_id="dump", configuration_path=str(DUMP))
        created = await _call(
            client, "rules_create", source_structure="dump", target_structure="dump"
        )
        project = created["project_id"]
        first = await _call(
            client,
            "pko_create_many",
            project_id=project,
            source_structure="dump",
            target_structure="dump",
            kind="Справочник",
            offset=0,
            limit=1,
        )
        second = await _call(
            client,
            "pko_create_many",
            project_id=project,
            source_structure="dump",
            target_structure="dump",
            kind="Справочник",
            offset=1,
            limit=1,
        )
        assert first["mode"] == "preview"
        assert first["summary"]["planned"] == 3
        assert first["summary"]["skipped"] == 0
        assert first["preview_hash"] == second["preview_hash"]
        assert first["has_more"] is True
        assert first["total"] == 3
        assert first["offset"] == 0
        assert first["limit"] == 1
        assert first["items"][0]["status"] == "planned"
        assert first["items"][0]["code"] != second["items"][0]["code"]
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is False

        refused = await _error(
            client,
            "pko_create_many",
            project_id=project,
            source_structure="dump",
            target_structure="dump",
            kind="Справочник",
            mode="apply",
        )
        assert refused["code"] == "preview_required"
        assert refused["preview_hash"] == first["preview_hash"]
        assert (await _call(client, "rules_overview", project_id=project))["modified"] is False

        applied = await _call(
            client,
            "pko_create_many",
            project_id=project,
            source_structure="dump",
            target_structure="dump",
            kind="Справочник",
            mode="apply",
            expected_preview_hash=first["preview_hash"],
        )
        assert applied["mode"] == "apply"
        assert applied["summary"]["created"] == 3
        assert applied["preview_hash"] == first["preview_hash"]
        overview = await _call(client, "rules_overview", project_id=project)
        assert overview["modified"] is True
        assert overview["counts"]["pko"] == 3


async def test_download_link_after_rules_save_matches_hash(service: Kd2Service) -> None:
    """rules_save, затем download_link и GET: байты и SHA-256 совпадают с файлом."""
    async with Client(create_server(service)) as client:
        opened = await _call(client, "rules_open", path=str(DATA / "exchange_rules.xml"))
        saved = await _call(
            client,
            "rules_save",
            project_id=opened["project_id"],
            path="out/rules.xml",
            acknowledge_errors=True,
        )
        link = await _call(client, "download_link", path=saved["path"])
    raw = Path(saved["path"]).read_bytes()
    expected = hashlib.sha256(raw).hexdigest()
    assert link["sha256"] == expected
    assert link["size"] == len(raw)
    transport = httpx.ASGITransport(app=create_app(service))
    async with httpx.AsyncClient(transport=transport, base_url="http://files.test") as http:
        response = await http.get(urlsplit(link["url"]).path)
    assert response.status_code == 200
    assert response.content == raw
    assert response.headers["x-content-sha256"] == expected


async def test_upload_link_put_then_rules_open(service: Kd2Service) -> None:
    """upload_link, PUT и rules_open по пути ответа открывают закачанные правила."""
    raw = (DATA / "exchange_rules.xml").read_bytes()
    expected = hashlib.sha256(raw).hexdigest()
    async with Client(create_server(service)) as client:
        link = await _call(client, "upload_link", name="ПравилаОбмена.xml")
        transport = httpx.ASGITransport(app=create_app(service))
        async with httpx.AsyncClient(transport=transport, base_url="http://files.test") as http:
            response = await http.put(urlsplit(link["url"]).path, content=raw)
        assert response.status_code == 200
        body = response.json()
        assert body["size"] == len(raw)
        assert body["sha256"] == expected
        assert Path(link["path"]).read_bytes() == raw
        opened = await _call(client, "rules_open", path=link["path"])
    assert opened["kind"] == "exchange"
    assert opened["counts"]["pko"] > 0


def _load_nearest_structures(
    service: Kd2Service,
    source_values: list[tuple[str, str]],
    target_values: list[tuple[str, str]],
) -> None:
    for structure, values in (("source", source_values), ("target", target_values)):
        builder = StructureBuilder(service.store.path(structure))
        builder.add("Перечисление", "Виды", values=values)
        builder.conn.commit()
        builder.conn.close()


async def test_match_values_nearest_row_shape(service: Kd2Service) -> None:
    _load_nearest_structures(service, [("Депонировано", "")], [("Задепонировано", "")])
    async with Client(create_server(service)) as client:
        page = await _call(
            client,
            "match_values",
            source_structure="source",
            target_structure="target",
            source_object="Перечисление.Виды",
            target_object="Перечисление.Виды",
        )
    unmatched = next(
        row for row in page["items"] if row["source"] and row["source"]["name"] == "Депонировано"
    )
    assert unmatched == {
        "confidence": "нет пары",
        "auto": False,
        "source": {
            "name": "Депонировано",
            "kind": "Значение",
            "path": "Депонировано",
            "synonym": "",
            "types": [],
        },
        "target": None,
        "nearest": [{"name": "Задепонировано", "score": 0.92, "taken": False}],
    }
    assert page["total"] == 2
    assert page["offset"] == 0
    assert page["limit"] == 50
    assert page["has_more"] is False


async def test_match_values_nearest_from_other_page_marks_taken(service: Kd2Service) -> None:
    _load_nearest_structures(
        service,
        [("Задепонировано", ""), ("Депонировано", "")],
        [("Задепонировано", ""), ("Прочее", "")],
    )
    async with Client(create_server(service)) as client:
        full = await _call(
            client,
            "match_values",
            source_structure="source",
            target_structure="target",
            source_object="Перечисление.Виды",
            target_object="Перечисление.Виды",
        )
        offset = next(
            index
            for index, row in enumerate(full["items"])
            if row["source"] and row["source"]["name"] == "Депонировано"
        )
        page = await _call(
            client,
            "match_values",
            source_structure="source",
            target_structure="target",
            source_object="Перечисление.Виды",
            target_object="Перечисление.Виды",
            offset=offset,
            limit=1,
        )
    assert page["offset"] == offset
    assert page["limit"] == 1
    assert page["total"] == full["total"]
    assert page["has_more"] is (offset + 1 < full["total"])
    [row] = page["items"]
    assert row["source"]["name"] == "Депонировано"
    # Задепонировано стоит на предыдущей странице и уже занято парой по имени.
    assert row["nearest"] == [{"name": "Задепонировано", "score": 0.92, "taken": True}]
    first = full["items"][0]
    assert first["target"]["name"] == "Задепонировано"
    assert first["source"]["name"] == "Задепонировано"


async def test_match_values_nearest_scores_only_page_rows(
    service: Kd2Service, monkeypatch: pytest.MonkeyPatch
) -> None:
    source_values = [(f"Источник{index}", "") for index in range(12)]
    target_values = [(f"Приёмник{index}", "") for index in range(12)]
    target_values[0] = ("Источник0Похожий", "")
    _load_nearest_structures(service, source_values, target_values)
    seen: list[str] = []

    def counted(
        source_names: list[str], candidates: list[Candidate]
    ) -> dict[str, tuple[NearestValue, ...]]:
        seen.extend(source_names)
        return nearest_values(source_names, candidates)

    monkeypatch.setattr("kd_rules_mcp.service.matching.nearest_values", counted)
    async with Client(create_server(service)) as client:
        full = await _call(
            client,
            "match_values",
            source_structure="source",
            target_structure="target",
            source_object="Перечисление.Виды",
            target_object="Перечисление.Виды",
            limit=200,
        )
        seen.clear()
        offset = next(
            index
            for index, row in enumerate(full["items"])
            if row["source"] and row["target"] is None
        )
        page_source = full["items"][offset]["source"]["name"]
        page = await _call(
            client,
            "match_values",
            source_structure="source",
            target_structure="target",
            source_object="Перечисление.Виды",
            target_object="Перечисление.Виды",
            offset=offset,
            limit=1,
        )
    assert page["limit"] == 1
    assert page["items"][0]["source"]["name"] == page_source
    assert seen == [page_source]
