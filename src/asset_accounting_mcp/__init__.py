"""Read-only MCP server for the fixed-asset accounting register."""

import os

# Must run before pydantic is first imported: pydantic-core reads it once and caches it. Keeps the
# "For further information visit https://errors.pydantic.dev/..." line out of validation errors that models read.
# (Pinned by tests/protocol, which runs the real entry point in a subprocess.)
os.environ.setdefault("PYDANTIC_ERRORS_INCLUDE_URL", "0")

__version__ = "2.0.0.dev0"
