"""Reviews chosen by risk (plan rule V9, aifp.orchestrator.risk): what a task touches decides
whether it is reviewed, and which reviews go first when the plan is full."""

from __future__ import annotations

from typing import Any

import pytest

from aifp.orchestrator import risk
from aifp.orchestrator.plan import MAX_TASKS, validate
from tests.unit.test_orchestrator_core import graph, task


def classes(**overrides: Any) -> tuple[str, ...]:
    values: dict[str, Any] = {
        "task_type": "implement_backend",
        "title": "Items list",
        "spec": "Implement the items list.",
        "owned_paths": ["app/items/**"],
    }
    values.update(overrides)
    return risk.classify(**values)


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        # by the paths a task owns
        ({"owned_paths": ["backend/app/auth/service.py"]}, ("authentication",)),
        ({"owned_paths": ["src/features/login/LoginForm.tsx"]}, ("authentication",)),
        ({"owned_paths": ["app/core/permissions.py"]}, ("permissions",)),
        ({"owned_paths": ["app/billing/**"]}, ("payments",)),
        ({"owned_paths": ["app/core/apiKeys.ts"]}, ("secrets",)),
        ({"owned_paths": ["app/core/api_key.py"]}, ("secrets",)),
        ({"owned_paths": ["app/jobs/purge_accounts.py"]}, ("data_change",)),
        ({"owned_paths": ["app/files/uploads.py"]}, ("files",)),
        ({"owned_paths": ["app/webhooks/**"]}, ("external_calls",)),
        # by what the title and the spec say
        ({"title": "Password reset"}, ("authentication",)),
        ({"spec": "Only admins may archive a course."}, ("permissions",)),
        ({"spec": "Charge the card and store the invoice."}, ("payments",)),
        ({"spec": "Encrypt the token before storing it."}, ("secrets",)),
        ({"spec": "Delete the account and everything it owns."}, ("data_change",)),
        ({"spec": "Users upload a CSV of contacts."}, ("files",)),
        ({"spec": "Send an email when the order ships."}, ("external_calls",)),
        ({"spec": "Call the Stripe API from a webhook."}, ("payments", "external_calls")),
        # a schema migration that changes what is already there
        (
            {
                "task_type": "implement_db_migration",
                "spec": "Rename orders.total and backfill it.",
                "owned_paths": ["migrations/0004.py"],
            },
            ("data_change",),
        ),
    ],
)
def test_a_task_is_classified_by_its_paths_and_its_words(
    overrides: dict[str, Any], expected: tuple[str, ...]
) -> None:
    assert classes(**overrides) == expected


@pytest.mark.parametrize(
    "overrides",
    [
        {},
        {"owned_paths": ["app/authors/**"], "title": "Authors list"},  # not "auth"
        {"owned_paths": ["src/styles/tokens.css"], "title": "Design tokens"},
        {"owned_paths": ["src/hooks/useCallback.ts"]},
        {"owned_paths": ["app/orders/**"], "spec": "List, create and edit orders."},
        {"spec": "Show the training sessions of the week."},
        {"spec": "The person in charge of a course is shown on its page."},
        {
            "task_type": "implement_db_migration",
            "spec": "Create the courses table.",
            "owned_paths": ["migrations/0001.py"],
        },
    ],
)
def test_ordinary_work_is_in_no_risk_class(overrides: dict[str, Any]) -> None:
    assert classes(**overrides) == ()


def test_the_text_of_a_tasks_requirements_counts() -> None:
    texts = {"REQ-0007": "A customer pays by card at checkout.", "REQ-0008": "Items are listed."}
    assert risk.requirement_texts(["REQ-0007", "REQ-0404"], texts).startswith("A customer pays")
    assert classes(requirement_text=risk.requirement_texts(["REQ-0007"], texts)) == ("payments",)
    assert classes(requirement_text=risk.requirement_texts(["REQ-0008"], texts)) == ()
    assert risk.requirement_texts(["REQ-0007"], None) == ""


def test_classes_come_in_a_fixed_order_and_the_heaviest_scores_highest() -> None:
    found = classes(
        owned_paths=["app/webhooks/stripe.py", "app/auth/tokens.py"],
        spec="Verify the signature and upload the receipt.",
    )
    assert found == ("authentication", "payments", "secrets", "files", "external_calls")
    assert risk.score(("authentication",)) > risk.score(("files", "external_calls"))
    assert risk.score(("payments", "files")) > risk.score(("payments",))
    assert risk.score(()) == (0, 0)
    told = risk.focus(("authentication", "files"))
    assert told.startswith("Risk areas (look hardest here): authentication and sessions, file")
    assert "- file upload and download: the files:" in told
    assert risk.focus(()) == ""


# --- V9: the reviews a plan gets ---------------------------------------------------------------


def reviews(plan: Any) -> dict[str, Any]:
    return {t.key: t for t in plan.tasks if t.task_type == "review_code"}


def test_a_small_task_in_a_risk_class_is_reviewed_and_the_review_says_why() -> None:
    raw = graph(
        task("login", estimate={"complexity": "s"}, owned_paths=["app/auth/login.py"]),
        task("items", estimate={"complexity": "s"}),
        task("reports", estimate={"complexity": "m"}),
    )
    plan = validate(raw, reviews=True)
    added = reviews(plan)
    assert set(added) == {"review-login", "review-reports"}  # the small, plain task is not
    review = added["review-login"]
    assert review.risk == ("authentication",)
    assert "Risk areas (look hardest here): authentication and sessions." in review.spec
    assert review.read_paths == ("app/auth/login.py",)
    assert added["review-reports"].risk is None
    assert "Risk areas" not in added["review-reports"].spec
    assert "V9 added review-login: login touches authentication" in plan.notes
    assert "V9 added review-reports: reports is sized m" in plan.notes
    # The classes are in the plan the run stores, so the screens can show why it was reviewed.
    stored = {t["key"]: t for t in plan.snapshot()["tasks"]}
    assert stored["review-login"]["risk"] == ["authentication"]


def test_a_requirements_wording_gets_its_task_reviewed() -> None:
    raw = graph(task("orders", estimate={"complexity": "s"}, requirements=["REQ-0007"]))
    assert reviews(validate(raw, reviews=True)) == {}
    plan = validate(
        raw, reviews=True, requirement_text={"REQ-0007": "A customer can refund an order."}
    )
    assert reviews(plan)["review-orders"].risk == ("payments",)


def test_wiring_and_planned_fixes_are_reviewed_only_when_they_touch_a_risk_class() -> None:
    raw = graph(
        task(
            "wire-auth",
            role="integrator",
            task_type="integrate",
            owned_paths=["app/main.py"],
            spec="Mount the login router and the session middleware.",
            estimate={"complexity": "l"},
        ),
        task(
            "wire-rest",
            role="integrator",
            task_type="integrate",
            owned_paths=["app/routes.py"],
            estimate={"complexity": "l"},
        ),
        task(
            "tests-auth",
            role="testing",
            task_type="generate_tests",
            owned_paths=["tests/test_login.py"],
            spec="Test the login.",
        ),
    )
    plan = validate(raw, reviews=True)
    assert set(reviews(plan)) == {"review-wire-auth"}  # tests are never reviewed
    assert "V9 added review-wire-auth: wire-auth touches authentication" in plan.notes


def test_a_copied_starter_kit_is_not_reviewed() -> None:
    kit = task(
        "starter-kit",
        role="integrator",
        task_type="scaffold",
        owned_paths=["app/auth/**"],
        spec="Copy the kit: sign-in, roles and uploads.",
        estimate={"complexity": "s"},
    )
    by_model = validate(graph(kit), reviews=True)
    assert set(reviews(by_model)) == {"review-starter-kit"}
    copied = validate(graph({**kit, "kit": {"key": "fastapi-react"}}), reviews=True)
    assert reviews(copied) == {}


def test_at_the_task_limit_the_lowest_risk_reviews_are_dropped_first() -> None:
    # 197 tasks leave room for three reviews; five tasks want one.
    filler = [
        task(f"t{i:03}", estimate={"complexity": "s"}, owned_paths=[f"app/m{i:03}/**"])
        for i in range(MAX_TASKS - 8)
    ]
    wanted = [
        task("big-plain", estimate={"complexity": "l"}),
        task("mid-plain", estimate={"complexity": "m"}),
        task("mail", estimate={"complexity": "s"}, spec="Send an email to the customer."),
        task("pay", estimate={"complexity": "s"}, owned_paths=["app/payments/**"]),
        task("signin", estimate={"complexity": "m"}, owned_paths=["app/auth/**"]),
    ]
    plan = validate(graph(*filler, *wanted), reviews=True)
    assert len(plan.tasks) == MAX_TASKS
    # Sign-in and payments weigh the same and sign-in is also larger; the email comes next.
    assert set(reviews(plan)) == {"review-signin", "review-pay", "review-mail"}
    dropped = [n for n in plan.notes if n.startswith("V9 no review")]
    assert dropped == [
        "V9 no review for big-plain: the plan is at its task limit",
        "V9 no review for mid-plain: the plan is at its task limit",
    ]


def test_with_one_place_left_the_larger_of_two_plain_tasks_keeps_its_review() -> None:
    filler = [
        task(f"t{i:03}", estimate={"complexity": "s"}, owned_paths=[f"app/m{i:03}/**"])
        for i in range(MAX_TASKS - 3)
    ]
    plan = validate(
        graph(
            *filler,
            task("mid-plain", estimate={"complexity": "m"}),
            task("big-plain", estimate={"complexity": "l"}),
        ),
        reviews=True,
    )
    assert set(reviews(plan)) == {"review-big-plain"}
