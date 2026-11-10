"""Document segmentation (03 §8.1, 14 §6.1 step 1): structure-aware chunks with source lines."""

from __future__ import annotations

import json
from typing import Any

from aifp.documents.extract import MAX_CHARS, Chunk, can_extract, extract

MD = """Intro line.

# Shop PRD

## Goals

Sell things.
Fast.

## Empty section

## API

| Method | Path |
|---|---|
| GET | /items |

```python
def f():
    return 1
```

Closing words.
"""


def rows(chunks: list[Chunk]) -> list[tuple[Any, ...]]:
    return [
        (c.kind, c.heading_path, c.content.split("\n")[0], c.metadata.get("lines")) for c in chunks
    ]


def test_markdown_structure() -> None:
    chunks = extract("text/markdown", "md", MD)
    assert rows(chunks) == [
        ("text", (), "Intro line.", [1, 1]),
        ("text", ("Shop PRD", "Goals"), "Sell things.", [7, 8]),
        ("heading", ("Shop PRD", "Empty section"), "Empty section", [10, 10]),
        ("table", ("Shop PRD", "API"), "| Method | Path |", [14, 16]),
        ("code", ("Shop PRD", "API"), "```python", [18, 21]),
        ("text", ("Shop PRD", "API"), "Closing words.", [23, 23]),
    ]
    assert chunks[4].metadata["language"] == "python"
    assert chunks[1].content == "Sell things.\nFast."


def test_large_blocks_split_at_line_ends() -> None:
    text = "\n\n".join(f"Paragraph {i}. " + "word " * 150 for i in range(12))
    chunks = extract("text/plain", "txt", text)
    assert len(chunks) > 1
    assert all(len(c.content) <= MAX_CHARS for c in chunks)
    assert all(c.kind == "text" for c in chunks)
    assert chunks[0].metadata["lines"][0] == 1
    assert chunks[-1].metadata["lines"][1] == 23
    # Nothing is lost.
    assert sum(c.content.count("Paragraph ") for c in chunks) == 12
    long_line = extract("text/plain", "txt", "x" * (MAX_CHARS * 2 + 10))
    assert [len(c.content) for c in long_line] == [MAX_CHARS, MAX_CHARS, 10]


def test_csv_tables_repeat_the_header() -> None:
    text = "name,qty\n" + "\n".join(f"item{i},{i}" for i in range(120)) + "\n"
    chunks = extract("text/csv", "csv", text)
    assert [c.metadata["rows"] for c in chunks] == [[1, 50], [51, 100], [101, 120]]
    assert all(c.kind == "table" and c.content.startswith("name | qty\n") for c in chunks)
    assert chunks[2].content.endswith("item119 | 119")


def test_openapi_operations_and_schemas() -> None:
    spec = {
        "openapi": "3.1.0",
        "info": {"title": "Shop API"},
        "paths": {
            "/items": {
                "get": {"operationId": "listItems", "summary": "List items"},
                "post": {"operationId": "createItem", "description": "Create one.\nMore."},
                "parameters": [],
            }
        },
        "components": {"schemas": {"Item": {"type": "object"}}},
    }
    for media, ext, text in (
        ("application/json", "json", json.dumps(spec)),
        ("application/yaml", "yaml", __import__("yaml").safe_dump(spec)),
    ):
        chunks = extract(media, ext, text)
        assert [(c.kind, c.content.split("\n")[0]) for c in chunks] == [
            ("api_operation", "GET /items: List items"),
            ("api_operation", "POST /items: Create one."),
            ("schema_entity", "Schema Item"),
        ]
        assert chunks[0].metadata == {
            "method": "GET",
            "path": "/items",
            "operation_id": "listItems",
        }
        assert chunks[0].heading_path == ("Shop API", "paths")
        assert chunks[2].metadata == {"entity": "Item"}
    # Other JSON, and broken JSON, stay as code.
    assert [c.kind for c in extract("application/json", "json", '{"a": 1}')] == ["code"]
    assert [c.kind for c in extract("application/json", "json", "{broken")] == ["code"]


def test_sql_tables_and_source_files() -> None:
    ddl = (
        '-- schema\nSET x = 1;\n\nCREATE TABLE IF NOT EXISTS "orders" (\n  id int\n);\n\n'
        "create table items (id int);\nINSERT INTO items VALUES (1);\n"
    )
    chunks = extract("text/plain", "sql", ddl)
    assert [(c.kind, c.metadata.get("entity"), c.metadata["lines"]) for c in chunks] == [
        ("code", None, [1, 3]),
        ("schema_entity", "orders", [4, 6]),
        ("schema_entity", "items", [8, 8]),
        ("code", None, [9, 10]),
    ]
    source = extract("text/plain", "py", "def f():\n    return 1\n")
    assert [(c.kind, c.metadata["language"]) for c in source] == [("code", "py")]


def test_can_extract() -> None:
    assert can_extract("text/markdown")
    assert can_extract("application/json")
    assert not can_extract("application/pdf")
    assert not can_extract("image/png")
    assert extract("text/plain", "txt", "") == []
