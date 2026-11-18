"""Imports the ``models.py`` of every module in ``app/modules``, so ``Base.metadata`` knows every
table: Alembic and the tests call :func:`load_all_models`. A new module needs no registration."""

from __future__ import annotations

import importlib
import pkgutil

import app.modules


def load_all_models() -> list[str]:
    loaded: list[str] = []
    for info in sorted(pkgutil.iter_modules(app.modules.__path__), key=lambda m: m.name):
        if not info.ispkg:
            continue
        name = f"app.modules.{info.name}.models"
        try:
            importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name == name:  # the module has no models
                continue
            raise
        loaded.append(info.name)
    return loaded
