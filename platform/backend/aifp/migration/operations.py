"""The modernization operations a user can choose (13 §2.17 enum ``modernize_operation``,
15 §16), with the names people read. The planner's rules for each are in
:mod:`aifp.agents.modernize`; the change report (:mod:`aifp.migration.change_report`) names them
too."""

from __future__ import annotations

from typing import Literal, get_args

Operation = Literal[
    "code_refactoring",
    "framework_upgrade",
    "dependency_upgrade",
    "performance_optimization",
    "ui_modernization",
    "backend_modernization",
    "database_optimization",
    "security_improvements",
    "architecture_improvements",
    "add_features",
    "implement_missing",
    "improve_testing",
    "generate_docs",
]
OPERATIONS: tuple[str, ...] = get_args(Operation)
LABELS: dict[str, str] = {
    "code_refactoring": "Code modernization and refactoring",
    "framework_upgrade": "Framework upgrade",
    "dependency_upgrade": "Dependency upgrade",
    "performance_optimization": "Performance optimization",
    "ui_modernization": "UI modernization",
    "backend_modernization": "Backend modernization",
    "database_optimization": "Database optimization",
    "security_improvements": "Security improvements",
    "architecture_improvements": "Architecture improvements",
    "add_features": "Feature enhancement",
    "implement_missing": "Implement missing functionality",
    "improve_testing": "Improve testing",
    "generate_docs": "Generate documentation",
}
