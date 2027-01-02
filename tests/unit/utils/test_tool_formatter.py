"""Unit tests for tool_formatter utilities."""

from typing import Any, SupportsIndex

import pytest

from models.common.tools import CatalogToolParameter, ListedMcpTool
from utils.tool_formatter import (
    build_catalog_tool,
    extract_clean_description,
    input_schema_to_parameters,
    translate_vector_store_ids_to_user_facing,
)


class TestInputSchemaToParameters:
    """Tests for converting tool input schemas into catalog parameters."""

    @pytest.mark.parametrize(
        "schema", [None, {}, {"type": "object"}, {"properties": {}}]
    )
    def test_schema_without_properties_has_no_parameters(
        self, schema: dict[str, Any] | None
    ) -> None:
        """Return an empty parameter list when there are no properties."""
        assert not input_schema_to_parameters(schema)

    def test_preserves_order_types_and_defaults(self) -> None:
        """Read required names and preserve explicit false-valued defaults."""
        schema = {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search phrase"},
                "include_archived": {"type": "boolean", "default": False},
                "scope": {},
            },
            "required": ["query"],
        }

        assert input_schema_to_parameters(schema) == [
            CatalogToolParameter(
                name="query",
                description="Search phrase",
                parameter_type="string",
                required=True,
            ),
            CatalogToolParameter(
                name="include_archived",
                description="",
                parameter_type="boolean",
                default=False,
            ),
            CatalogToolParameter(name="scope", description="", parameter_type="string"),
        ]


class TestExtractCleanDescription:
    """Tests for extracting user-facing descriptions from metadata."""

    def test_prefers_first_substantive_paragraph(self) -> None:
        """Skip metadata, whitespace, and short text before the first description."""
        description = (
            "  TOOL_NAME=lookup\n\n"
            "USECASE=Find a record by its identifier.\n\n"
            "INSTRUCTIONS=Method details that should not appear in the catalog.\n\n"
            "   \n\n"
            "Quick lookup\n\n"
            "  Retrieve the current record for a project.  \n\n"
            "The second paragraph gives more detail."
        )

        assert extract_clean_description(description) == (
            "Retrieve the current record for a project."
        )

    def test_uses_usecase_without_substantive_description(self) -> None:
        """Read the use case from a line within a metadata paragraph."""
        description = (
            "TOOL_NAME=lookup\nUSECASE=  Find a record by its identifier.  \n\nLookup"
        )

        assert (
            extract_clean_description(description) == "Find a record by its identifier."
        )

    @pytest.mark.parametrize(("length", "suffix"), [(200, ""), (201, "...")])
    def test_fallback_truncates_only_above_limit(
        self, length: int, suffix: str
    ) -> None:
        """Keep fallback metadata at 200 characters and mark truncation above it."""
        description = "TOOL_NAME=".ljust(length, "x")

        assert extract_clean_description(description) == description[:200] + suffix

    @pytest.mark.parametrize(("length", "suffix"), [(20, ""), (201, "...")])
    def test_falls_back_if_parsing_raises(
        self, length: int, suffix: str, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Log a parsing failure and return the available text within the limit."""

        class FailingSplit(str):
            """Text whose split operation raises to exercise recovery."""

            def split(
                self, sep: str | None = None, maxsplit: SupportsIndex = -1, /
            ) -> list[str]:
                """Raise a parsing error while preserving access to the text."""
                raise ValueError("split failed")

        description = FailingSplit("x" * length)

        assert extract_clean_description(description) == description[:200] + suffix
        assert "Failed to extract clean description: split failed" in caplog.text


class TestBuildCatalogTool:
    """Tests for constructing tools for the catalog response."""

    def test_projects_metadata_and_input_schema(self) -> None:
        """Use the cleaned description and preserve the tool's source metadata."""
        tool = ListedMcpTool(
            name="lookup",
            description="TOOL_NAME=lookup\n\nRetrieve the current record for a project.",
            input_schema={"properties": {"limit": {"type": "integer", "default": 10}}},
        )

        catalog_tool = build_catalog_tool(tool, "mcp", "project-tools", "projects")

        assert catalog_tool.model_dump() == {
            "identifier": "lookup",
            "description": "Retrieve the current record for a project.",
            "parameters": [
                {
                    "name": "limit",
                    "description": "",
                    "parameter_type": "integer",
                    "required": False,
                    "default": 10,
                }
            ],
            "provider_id": "mcp",
            "toolgroup_id": "project-tools",
            "server_source": "projects",
            "type": "tool",
        }

    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            (None, ""),
            ("  Lookup by identifier.  ", "  Lookup by identifier.  "),
            ("DISPLAY_NAME=Lookup\nUSECASE=Find records.", "Find records."),
        ],
    )
    def test_description_variants(self, description: str | None, expected: str) -> None:
        """Default missing descriptions and clean descriptions with metadata markers."""
        tool = ListedMcpTool(name="lookup", description=description)

        catalog_tool = build_catalog_tool(tool, "mcp", "project-tools", "projects")

        assert catalog_tool.description == expected
        assert not catalog_tool.parameters


class TestTranslateVectorStoreIdsToUserFacing:
    """Tests for translate_vector_store_ids_to_user_facing."""

    def test_empty_mapping_returns_new_list_same_tool_objects(self) -> None:
        """When mapping is empty, return a new list with the same tool dicts."""
        tools: list[dict[str, Any]] = [
            {"type": "file_search", "vector_store_ids": ["vs-1"]},
        ]
        result = translate_vector_store_ids_to_user_facing(tools, {})
        assert result is not tools
        assert result == tools
        assert result[0] is tools[0]

    def test_file_search_vector_store_ids_mapped(self) -> None:
        """file_search tools get vector_store_ids rewritten via mapping."""
        tools: list[dict[str, Any]] = [
            {
                "type": "file_search",
                "vector_store_ids": ["llama-vs", "other-vs"],
            },
        ]
        mapping = {"llama-vs": "user-rag-a", "other-vs": "user-rag-b"}
        result = translate_vector_store_ids_to_user_facing(tools, mapping)
        assert result[0]["vector_store_ids"] == ["user-rag-a", "user-rag-b"]
        assert result[0]["type"] == "file_search"

    def test_unmapped_id_passthrough(self) -> None:
        """IDs absent from mapping are left unchanged."""
        tools: list[dict[str, Any]] = [
            {"type": "file_search", "vector_store_ids": ["known", "unknown-id"]},
        ]
        result = translate_vector_store_ids_to_user_facing(
            tools, {"known": "user-facing"}
        )
        assert result[0]["vector_store_ids"] == ["user-facing", "unknown-id"]

    def test_non_file_search_tool_unchanged_identity(self) -> None:
        """Non-file_search entries are appended as the same dict instance."""
        mcp_tool: dict[str, Any] = {"type": "mcp", "server_url": "http://x"}
        tools: list[dict[str, Any]] = [mcp_tool]
        result = translate_vector_store_ids_to_user_facing(tools, {"any": "mapping"})
        assert len(result) == 1
        assert result[0] is mcp_tool

    def test_file_search_new_dict_instance(self) -> None:
        """file_search entries are copied so original tool dict is not mutated."""
        original: dict[str, Any] = {
            "type": "file_search",
            "vector_store_ids": ["vs-1"],
        }
        tools: list[dict[str, Any]] = [original]
        result = translate_vector_store_ids_to_user_facing(tools, {"vs-1": "u-1"})
        assert result[0] is not original
        assert original["vector_store_ids"] == ["vs-1"]

    def test_mixed_tools_order_preserved(self) -> None:
        """Order and handling per type are stable across a mixed tool list."""
        tools: list[dict[str, Any]] = [
            {"type": "file_search", "vector_store_ids": ["a"]},
            {"type": "function", "name": "fn"},
            {"type": "file_search", "vector_store_ids": ["b", "c"]},
        ]
        result = translate_vector_store_ids_to_user_facing(
            tools, {"a": "A", "b": "B", "c": "C"}
        )
        assert [t["type"] for t in result] == ["file_search", "function", "file_search"]
        assert result[0]["vector_store_ids"] == ["A"]
        assert result[1] is tools[1]
        assert result[2]["vector_store_ids"] == ["B", "C"]
