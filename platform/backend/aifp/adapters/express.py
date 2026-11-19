"""Express adapter (08 §E3, 10 E4.4): a Node backend, generated (TypeScript) or imported as a
migration's source (JavaScript or TypeScript).

- detect: a ``package.json`` at the worktree root whose dependencies include ``express`` (and
  neither ``@nestjs/core`` nor the React + Vite pair, which other adapters own);
- install, compile, tests, audit: see ``NodeBackend``;
- build: ``npm run build`` when the project defines it;
- start: ``npm run dev`` for development and ``npm run start`` for the ``runtime`` gate;
- route listing (15 §5.2, P5 slice 10): ``express_routes.cjs`` loads the application's entry
  module with ``listen`` binding nothing and lists the routes Express registered, in the
  listing format the coverage check reads (:mod:`aifp.analysis.introspection`).

Database migrations: Prisma or Knex, see ``node_migration``.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

from aifp.adapters.node import NodeBackend, dependencies

ROUTE_LISTER = Path(__file__).with_name("express_routes.cjs")


@cache
def _lister() -> str:
    return ROUTE_LISTER.read_text(encoding="utf-8")


class ExpressAdapter(NodeBackend):
    key = "express-ts"
    introspection_tool = "express router stack"

    def detect(self, root: Path) -> bool:
        names = dependencies(root)
        return "express" in names and "@nestjs/core" not in names and not {"react", "vite"} <= names

    def dev_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "dev"]

    def prod_cmd(self, port: int) -> list[str]:
        return ["npm", "run", "start"]

    def introspect_cmd(self, output: str) -> list[str]:
        # The script travels on the command line: nothing is written into the project.
        return ["node", "-e", _lister(), output]
