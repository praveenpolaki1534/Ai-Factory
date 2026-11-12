"""Express (TypeScript) adapter (08 §E3, 10 E4.4): a Node backend of a generated app.

- detect: a ``package.json`` at the worktree root whose dependencies include ``express`` (and
  neither ``@nestjs/core`` nor the React + Vite pair, which other adapters own);
- install, compile, tests, audit: see ``NodeBackend``;
- build: ``npm run build`` when the project defines it;
- start: ``npm run dev`` for development and ``npm run start`` for the ``runtime`` gate.

Database migrations (Prisma, Knex) are not driven yet: ``db_migration`` reports ``not_run``.
"""

from __future__ import annotations

from pathlib import Path

from aifp.adapters.node import NodeBackend, dependencies


class ExpressAdapter(NodeBackend):
    key = "express-ts"

    def detect(self, root: Path) -> bool:
        names = dependencies(root)
        return "express" in names and "@nestjs/core" not in names and not {"react", "vite"} <= names

    def dev_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "dev"]

    def prod_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "start"]
