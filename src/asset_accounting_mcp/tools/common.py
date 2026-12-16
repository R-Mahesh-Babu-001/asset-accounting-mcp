"""Pieces shared by every tool. Do not put ``from __future__ import annotations`` in a module that defines a
tool function: the SDK derives the input schema from the function's real annotations."""

from __future__ import annotations

from typing import Any

from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_core import InitErrorDetails, PydanticCustomError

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


def _with_recovery_guidance(exc: ValidationError, valid_arguments: list[str]) -> ValidationError:
    """Same errors, same locations, same messages, except an unknown argument now lists the valid ones, so the
    model can correct a typo in one step. (A ValidationError cannot be subclassed or edited, so it is rebuilt.)"""
    rebuilt: list[InitErrorDetails] = []
    for err in exc.errors(include_url=False, include_context=False):
        message = err["msg"]
        if err["type"] == "extra_forbidden":
            message = f"Unknown argument. Valid arguments: {', '.join(valid_arguments)}."
        rebuilt.append(
            InitErrorDetails(type=PydanticCustomError(err["type"], message), loc=tuple(err["loc"]), input=err["input"])
        )
    return ValidationError.from_exception_data(exc.title, rebuilt)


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
    valid = [field.alias or name for name, field in base.model_fields.items()]

    def model_validate(cls: type[BaseModel], obj: Any, **kwargs: Any) -> BaseModel:
        try:
            return BaseModel.model_validate.__func__(cls, obj, **kwargs)  # type: ignore[attr-defined]
        except ValidationError as exc:
            raise _with_recovery_guidance(exc, valid) from None

    # Same class name on purpose: pydantic uses it as the error title and the published schema title.
    strict = type(base)(  # type: ignore[misc]
        base.__name__,
        (base,),
        {
            "model_config": ConfigDict(extra="forbid"),
            "__module__": base.__module__,
            "model_validate": classmethod(model_validate),
        },
    )
    tool.fn_metadata.arg_model = strict
    tool.parameters = {**tool.parameters, "additionalProperties": False}
