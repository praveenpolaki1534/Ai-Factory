"""Pair rules of the requirements unification (14 §6.1 steps 5, 7, 8)."""

from __future__ import annotations

from uuid import uuid4

from aifp.requirements.unify import Item, plan, relation, similarity, tokens


def item(key: str, statement: str, *, rank: int = 7, status: str = "draft") -> Item:
    words, numbers = tokens(statement)
    return Item(uuid4(), key, status, words, numbers, rank)


def test_tokens_split_words_and_numbers() -> None:
    words, numbers = tokens("The password MUST be at least 12 characters (max 64.0).")
    assert words == {"password", "least", "characters", "max"}
    assert numbers == ("12", "64")
    assert similarity(frozenset(), words) == 0.0
    assert similarity(words, words) == 1.0


def test_pair_rules() -> None:
    a = item("REQ-0001", "Users can export their orders as CSV files")
    same = item("REQ-0002", "Users can export orders as CSV files.")
    assert relation(a, same) == "duplicate"
    eight = item("REQ-0003", "Passwords have a minimum length of 8 characters")
    twelve = item("REQ-0004", "Passwords have a minimum length of 12 characters")
    assert relation(eight, twelve) == "conflict"
    assert relation(eight, a) is None
    # Close wording with the same numbers is only a candidate: a model has to confirm it.
    near = item("REQ-0005", "Registered users can export their orders as CSV files")
    assert relation(a, near) == "borderline"
    # A number on one side only is extra detail, not a contradiction.
    plain = item("REQ-0006", "Passwords have a minimum length in characters")
    assert relation(eight, plain) is None
    # Too short to judge.
    assert relation(item("REQ-0007", "Fast login"), item("REQ-0008", "Fast login")) is None


def test_plan_keeps_the_best_of_each_cluster() -> None:
    reference = item("REQ-0001", "Users can export their orders as CSV files", rank=6)
    prd = item("REQ-0002", "Users can export orders as CSV files", rank=0)
    confirmed = item("REQ-0003", "Users can export the orders as CSV files", status="confirmed")
    eight = item("REQ-0004", "Passwords have a minimum length of 8 characters", rank=6)
    twelve = item("REQ-0005", "Passwords have a minimum length of 12 characters", rank=0)
    # A duplicate of a conflicting statement leaves the conflict to the one that is kept.
    again = item("REQ-0006", "Passwords have a minimum length of 8 characters.", rank=6)
    duplicates, conflicts, borderline = plan([reference, prd, confirmed, eight, twelve, again])
    assert [[i.key for i in c] for c in duplicates] == [
        ["REQ-0003", "REQ-0002", "REQ-0001"],  # a person's confirmation, then precedence
        ["REQ-0004", "REQ-0006"],
    ]
    assert [[i.key for i in c] for c in conflicts] == [["REQ-0005", "REQ-0004"]]
    assert borderline == 0
    assert plan([]) == ([], [], 0)
