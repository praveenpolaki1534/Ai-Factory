"""Code context for attempts (14 §8 step 1, 07 §5.6): the deterministic query plan, path
matching, and the excerpt and pointer representations of a file."""

from __future__ import annotations

from aifp.agents.codecontext import _Candidate, boost_recent, outline, plan_query, pointer
from aifp.indexing.extract import analyse
from aifp.indexing.mentions import match as _match

ORDERS = '''"""Orders."""
from app.db import connect


class OrderService:
    """Places orders."""

    def create(self, order: dict) -> dict:
        """Create an order and reserve stock."""
        return order

    def cancel(self, order_id: str) -> None:
        pass


def helper() -> None:
    pass
'''


def test_plan_query() -> None:
    q = plan_query(
        "Add cancel to OrderService",
        {
            "goal": "Implement `OrderService.cancel` in app/orders.py; keep list_items working. "
            "See docs/api.md, e.g. the refund section.",
            "acceptance": ["`cancel` sets the status"],
        },
        ["app/orders.py", "app/**", "web/"],
        {"message": 'File "/workspace/tests/test_orders.py", line 3, in test_cancel'},
    )
    assert q.owned_files == ("app/orders.py",)
    assert q.owned_globs == ("app/**", "web/")
    assert q.names[:3] == ("OrderService.cancel", "cancel", "OrderService")
    assert "list_items" in q.names
    assert "e.g" not in q.names  # too short to be a name
    assert q.paths == ("app/orders.py", "docs/api.md")
    assert q.failure_paths == ("/workspace/tests/test_orders.py",)


def test_match_paths() -> None:
    visible = {"tests/test_orders.py", "app/orders.py"}
    assert _match("app/orders.py", visible) == "app/orders.py"
    assert _match("/workspace/tests/test_orders.py", visible) == "tests/test_orders.py"
    assert _match("other.py", visible) is None


def test_outline_and_pointer() -> None:
    symbols = analyse("app/orders.py", ORDERS.encode()).symbols
    text = outline("app/orders.py", ORDERS, symbols, {"app.orders.OrderService.cancel"})
    assert text.splitlines() == [
        "File: app/orders.py (17 lines). Outline; read the file with fs.read.",
        "L5-13 class OrderService — Places orders.",
        "  L8-10 def create(self, order: dict) -> dict — Create an order and reserve stock.",
        "  L12-13 def cancel(self, order_id: str) -> None",
        "    def cancel(self, order_id: str) -> None:",
        "        pass",
        "L16-17 def helper() -> None",
    ]
    assert pointer("app/orders.py", ORDERS, symbols) == (
        "app/orders.py: 17 lines; defines OrderService, helper"
    )
    notes = "\n".join(f"line {i}" for i in range(40))
    head = outline("docs/notes.md", notes, (), set()).splitlines()
    assert head[0] == "File: docs/notes.md (40 lines). First lines:"
    assert head[-1] == "[… 10 more lines]"


def test_files_changed_in_the_run_weigh_more() -> None:
    found = [_Candidate("app/a.py", "L5", 0.45), _Candidate("app/b.py", "L4", 0.95)]
    boost_recent(found, {"app/a.py", "app/b.py"})
    assert [(round(c.priority, 6), c.reasons) for c in found] == [
        (0.55, {"recent"}),
        (1.0, {"recent"}),  # capped
    ]
