"""Pieces shared by every tool. Do not put ``from __future__ import annotations`` in a module that defines a
tool function: the SDK derives the input schema from the function's real annotations."""

from __future__ import annotations

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import ConfigDict

# Every tool in this server only reads, never changes anything, can be repeated safely, and talks only to the
# one database (a closed world, not the open internet).
READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

# Offset is bounded so the schema has a real maximum; the register has about a thousand rows.
MAX_OFFSET = 100_000
# Largest value of a Postgres bigint / integer column, so numeric filters are rejected here with a clear message
# instead of failing inside the driver with an opaque "out of range" error.
MAX_BIGINT = 9_223_372_036_854_775_807
MAX_INT4 = 2_147_483_647


def forbid_unknown_arguments(server: MCPServer, tool_name: str) -> None:
    """Make ``tool_name`` reject unknown argument names instead of silently ignoring them.

    Why: the SDK's argument model ignores extra keys, so a misspelled filter (``costcenter``) would return
    an *unfiltered* answer with no error; a wrong result that looks right. After this call the tool returns a
    validation error naming the offending key, and its published input schema says ``additionalProperties:
    false``.

    This reaches into the SDK's tool registry (``_tool_manager``) because 2.3.0 exposes no public option. The
    SDK is pinned exactly (``mcp==2.3.0``) and tests/unit/test_tool_contract.py fails if an upgrade breaks it.
    """
    tool = server._tool_manager.get_tool(tool_name)
    if tool is None:
        raise RuntimeError(f"tool {tool_name!r} is not registered")
    base = tool.fn_metadata.arg_model
    strict = type(base)(
        base.__name__,
        (base,),
        {"model_config": ConfigDict(extra="forbid"), "__module__": base.__module__},
    )
    tool.fn_metadata.arg_model = strict
    tool.parameters = {**tool.parameters, "additionalProperties": False}
