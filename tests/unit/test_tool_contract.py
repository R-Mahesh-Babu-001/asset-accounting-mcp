"""One contract every tool must meet. It iterates over whatever the server lists, so a newly added tool is
checked automatically; there is no per-tool opt-in to forget."""

import re
import unittest

from mcp import Client

from tests.unit.helpers import make_server

PREFIX = "assetacct_"
SERVER_NAME = "asset-accounting-mcp"
UNBOUNDED_OK = {"boolean"}


def leaves(schema):
    """Yield the concrete (non-anyOf) sub-schemas of a property schema."""
    for branch in schema.get("anyOf", [schema]):
        yield branch


class ToolContract(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server, _ = make_server()
        async with Client(self.server) as client:
            self.tools = (await client.list_tools()).tools

    def test_at_least_one_tool(self):
        self.assertTrue(self.tools)

    def test_names_are_prefixed_snake_case_and_fit_the_client_name_limit(self):
        for t in self.tools:
            with self.subTest(tool=t.name):
                self.assertRegex(t.name, rf"^{PREFIX}[a-z][a-z0-9_]*$")
                # Clients expose tools as mcp__<server>__<tool>; Claude's API caps names at 64 characters.
                self.assertLessEqual(len(f"mcp__{SERVER_NAME}__{t.name}"), 64)
                self.assertTrue(t.title)

    def test_names_start_with_a_verb(self):
        for t in self.tools:
            verb = t.name.removeprefix(PREFIX).split("_")[0]
            with self.subTest(tool=t.name):
                self.assertIn(verb, {"get", "search", "list", "find", "count", "summarize"})

    def test_descriptions_say_what_when_and_when_not(self):
        for t in self.tools:
            with self.subTest(tool=t.name):
                self.assertGreater(len(t.description), 150)
                self.assertIn("Use when:", t.description)
                self.assertIn("Do not use for:", t.description)

    def test_annotations_are_exactly_read_only_idempotent_closed_world(self):
        for t in self.tools:
            a = t.annotations
            with self.subTest(tool=t.name):
                self.assertEqual((a.read_only_hint, a.destructive_hint, a.idempotent_hint, a.open_world_hint),
                                 (True, False, True, False))

    def test_input_schema_is_strict_documented_and_bounded(self):
        for t in self.tools:
            schema = t.input_schema
            with self.subTest(tool=t.name):
                self.assertEqual(schema["type"], "object")
                self.assertIs(schema.get("additionalProperties"), False, "unknown arguments must be rejected")
                for name, prop in schema["properties"].items():
                    with self.subTest(field=name):
                        self.assertTrue(prop.get("description"), "every field needs a description")
                        for leaf in leaves(prop):
                            kind = leaf.get("type")
                            if kind == "null" or "enum" in leaf or kind in UNBOUNDED_OK:
                                continue
                            if kind == "string":
                                self.assertIn("maxLength", leaf, "free-text fields need a length limit")
                            elif kind == "integer":
                                self.assertIn("minimum", leaf)
                                self.assertIn("maximum", leaf, "integers need an upper bound")
                            else:
                                self.fail(f"unbounded type {kind!r}")

    def test_output_is_a_documented_object_schema(self):
        for t in self.tools:
            with self.subTest(tool=t.name):
                out = t.output_schema
                self.assertEqual(out["type"], "object")
                self.assertNotIn("result", out["properties"], "no {'result': ...} wrapper")
                for name, prop in out["properties"].items():
                    self.assertTrue(prop.get("description") or "$ref" in prop or "anyOf" in prop, name)

    def test_descriptions_only_reference_tools_that_exist(self):
        names = {t.name for t in self.tools}
        for t in self.tools:
            for mentioned in set(re.findall(rf"{PREFIX}[a-z_]+", t.description)):
                with self.subTest(tool=t.name, mentions=mentioned):
                    self.assertIn(mentioned, names)
            for field, prop in t.input_schema["properties"].items():
                for mentioned in set(re.findall(rf"{PREFIX}[a-z_]+", prop.get("description", ""))):
                    with self.subTest(tool=t.name, field=field, mentions=mentioned):
                        self.assertIn(mentioned, names)

    async def test_unknown_arguments_are_rejected_not_silently_ignored(self):
        async with Client(self.server) as client:
            for t in self.tools:
                with self.subTest(tool=t.name):
                    result = await client.call_tool(t.name, {"definitely_not_a_field": 1})
                    self.assertTrue(result.is_error)
                    text = result.content[0].text
                    self.assertIn("definitely_not_a_field", text)
                    self.assertNotIn("Traceback", text)

    async def test_unknown_argument_error_tells_the_model_what_it_could_have_sent(self):
        async with Client(self.server) as client:
            for t in self.tools:
                with self.subTest(tool=t.name):
                    result = await client.call_tool(t.name, {"definitely_not_a_field": 1})
                    text = result.content[0].text
                    self.assertIn("Valid arguments:", text)
                    for valid in t.input_schema["properties"]:
                        self.assertIn(valid, text)

    async def test_other_validation_errors_keep_their_specific_message_and_field(self):
        async with Client(self.server) as client:
            result = await client.call_tool("assetacct_get_portfolio_summary", {"group_by": "bogus", "limit": 0})
        text = result.content[0].text
        self.assertIn("2 validation errors", text)
        self.assertIn("group_by", text)
        self.assertIn("Input should be 'none', 'status' or 'cost_center'", text)
        self.assertIn("limit", text)
        self.assertIn("greater than or equal to 1", text)


if __name__ == "__main__":
    unittest.main()
