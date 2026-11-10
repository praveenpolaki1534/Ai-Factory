"""The requirements analyst's pure parts (14 §6.1 step 3): validating the model's answer and
batching a document's chunks."""

from __future__ import annotations

import json

import pytest

from aifp.agents.analyst import BATCH_CHARS, RULES, batch_items, batches, parse_answer
from aifp.core.ids import uuid7


def test_answers_are_cleaned_not_trusted() -> None:
    raw = json.dumps(
        {
            "requirements": [
                {
                    "kind": "functional",
                    "title": "  Users can   sign in ",
                    "description": "With email and password.",
                    "priority": "must",
                    "sources": [0, 2, "3", True],
                    "acceptance_criteria": ["Wrong password is rejected", "", 7],
                    "ambiguity": "",
                },
                {"kind": "epic", "title": "Odd kind", "priority": "urgent"},
                {"kind": "functional", "title": "   "},
                "not an object",
            ]
        }
    )
    items = parse_answer(raw)
    assert items == [
        {
            "kind": "functional",
            "title": "Users can sign in",
            "description": "With email and password.",
            "priority": "must",
            "sources": [0, 2],  # only integers; booleans and strings are dropped
            "acceptance_criteria": ["Wrong password is rejected"],
            "ambiguity": "",
        },
        {
            "kind": "functional",  # an unknown kind or priority falls back to the default
            "title": "Odd kind",
            "description": "",
            "priority": "should",
            "sources": [],
            "acceptance_criteria": [],
            "ambiguity": "",
        },
    ]
    assert parse_answer('{"requirements": []}') == []
    for bad in ("[]", '{"items": []}', '{"requirements": "none"}'):
        with pytest.raises(ValueError, match="no requirements list"):
            parse_answer(bad)
    with pytest.raises(ValueError, match="Expecting"):
        parse_answer("not json")


def test_batches_and_the_untrusted_wrapper() -> None:
    chunks = [(uuid7(), i, "PRD > Goals", "x" * 10_000) for i in range(5)]
    groups = batches(chunks)
    assert [len(g) for g in groups] == [2, 2, 1]
    assert all(sum(len(c[3]) for c in g) <= BATCH_CHARS for g in groups)
    assert [c[1] for g in groups for c in g] == [0, 1, 2, 3, 4]  # nothing lost, order kept
    small = [(uuid7(), 0, "", "Users can sign in."), (uuid7(), 3, "PRD > Auth", "Reset by email.")]
    rules, body = batch_items("PRD.md", small)
    assert (rules.layer, rules.content) == ("L1", RULES)
    assert "untrusted data" in rules.content
    assert body.required
    assert body.content == (
        "Filename: PRD.md\n<untrusted_document>\n"
        "[0]\nUsers can sign in.\n\n[3] (PRD > Auth)\nReset by email.\n"
        "</untrusted_document>"
    )
