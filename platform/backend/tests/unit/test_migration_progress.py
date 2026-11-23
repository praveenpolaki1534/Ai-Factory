"""A migration's stage (15 §4) from its run's tasks and final checkpoint."""

from __future__ import annotations

from aifp.migration.progress import stage


def test_the_stage_follows_the_most_advanced_work() -> None:
    assert stage([], completed=False, final_checkpoint=None) == "planning"
    waiting = [("scaffold", "pending"), ("migrate_module", "pending")]
    assert stage(waiting, completed=False, final_checkpoint=None) == "planning"
    work = [("scaffold", "completed"), ("implement_db_migration", "running")]
    assert stage(work, completed=False, final_checkpoint=None) == "db_conversion"
    work += [("migrate_module", "running"), ("generate_tests", "pending")]
    assert stage(work, completed=False, final_checkpoint=None) == "module_migration"
    work += [("generate_tests", "completed"), ("generate_docs", "running")]
    assert stage(work, completed=False, final_checkpoint=None) == "reports"
    assert stage(work, completed=False, final_checkpoint="running") == "equivalence"
    assert stage(work, completed=False, final_checkpoint="debugging") == "fix_loop"
    assert stage(work, completed=True, final_checkpoint="passed") == "done"


def test_a_fix_to_a_modules_files_is_not_another_module() -> None:
    """A live migration of three modules said "4 of 3": a change request on the auth module's
    router was inserted with the type of the task it changes."""
    from aifp.migration.progress import modules_done

    tasks = [
        ("migrate_module", "completed", "plan"),
        ("migrate_module", "completed", "plan"),
        ("migrate_module", "completed", "plan"),
        ("migrate_module", "completed", "change_request"),
        ("migrate_module", "completed", "debug"),
        ("migrate_module", "running", "replan"),
        ("scaffold", "completed", "plan"),
    ]
    assert modules_done(tasks) == 3
    assert modules_done([*tasks, ("migrate_module", "completed", "replan")]) == 4
