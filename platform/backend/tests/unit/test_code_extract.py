"""The basic code-index extractors (14 §7.2): Python through ``ast``, TS/JS through the lexical
scanner, file classification, and the symbol ranking used by ``code.search_symbols`` (14 §8)."""

from __future__ import annotations

from aifp.indexing.extract import analyse, blob_marker, parseable
from aifp.indexing.lookup import score
from aifp.indexing.scripts import mask
from aifp.indexing.symbols import module_name
from aifp.workspace.service import _name_status

PYTHON = b'''"""Orders."""
from typing import TypeAlias

MAX_ITEMS = 50
limit = 3
Mapping: TypeAlias = dict[str, int]
type Pair = tuple[int, int]


class OrderService(Base):
    """Creates orders."""

    @router.post("/orders")
    async def create(self, order: Order) -> Order:
        """Create one.

        More detail."""
        return order

    def _hidden(self):
        def local():
            pass


def helper(x, *, y=2):
    return x

if TYPE_CHECKING:
    def typed() -> None: ...
'''

SCRIPT = b"""import { x } from "y";

/** The button.
 * @param props the props
 */
export function Button(props: Props) {
  const s = `a ${props.label + "}"} b`;
  if (/[{]/.test(s)) { return null; }
  function inner() {}
  return <div className="x">Don't {props.label}</div>;
}

export const useAuth = (token: string): Auth => {
  return { token };
};

export const MAX_RETRIES = 3;
const config = { a: 1 };
const double = (n: number) => n * 2;

export default class OrderService extends Base implements Svc {
  private readonly repo: Repo;
  constructor(
    repo: Repo,
  ) { this.repo = repo; }

  async create(order: Order): Promise<Order> {
    const items = [
      foo(),
    ];
    return order;
  }

  handleClick = (e: Event) => {
    console.log(e);
  };

  static get name(): string { return "x"; }
}

export interface Props {
  label: string;
}

export type Id = string | number;
type Shape = {
  a: string;
};
enum Color { Red, Green }
"""


def table(path: str, data: bytes) -> list[tuple[str, str, int, int]]:
    facts = analyse(path, data)
    return [(s.kind, s.qualified_name, s.start_line, s.end_line) for s in facts.symbols]


def test_python_symbols() -> None:
    facts = analyse("app/orders/service.py", PYTHON)
    assert (facts.language, facts.parse_status, facts.indexed, facts.line_count) == (
        "python",
        "parsed",
        True,
        29,
    )
    assert table("app/orders/service.py", PYTHON) == [
        ("module", "app.orders.service", 1, 29),
        ("constant", "app.orders.service.MAX_ITEMS", 4, 4),
        ("type", "app.orders.service.Mapping", 6, 6),
        ("type", "app.orders.service.Pair", 7, 7),
        ("class", "app.orders.service.OrderService", 10, 22),
        ("method", "app.orders.service.OrderService.create", 13, 18),  # from its decorator
        ("method", "app.orders.service.OrderService._hidden", 20, 22),  # not `local`
        ("function", "app.orders.service.helper", 25, 26),
        ("function", "app.orders.service.typed", 29, 29),  # under `if TYPE_CHECKING:`
    ]
    by_name = {s.name: s for s in facts.symbols}
    create = by_name["create"]
    assert create.signature == "async def create(self, order: Order) -> Order"
    assert create.docstring == "Create one.\n\nMore detail."
    assert create.metadata == {"decorators": ["router.post('/orders')"], "async": True}
    assert by_name["OrderService"].signature == "class OrderService(Base)"
    assert by_name["helper"].signature == "def helper(x, *, y=2)"
    assert by_name["service"].docstring == "Orders."
    assert create.parent == by_name["OrderService"].key
    assert by_name["OrderService"].parent == by_name["service"].key
    assert facts.public_signature_hash is not None


def test_python_tests_and_syntax_errors() -> None:
    source = b"def test_a():\n    pass\n\n\nclass TestB:\n    def test_c(self):\n        pass\n"
    assert [k for k, *_ in table("tests/test_orders.py", source)] == [
        "module",
        "test",
        "class",
        "test",
    ]
    assert [k for k, *_ in table("app/orders.py", source)] == [
        "module",
        "function",
        "class",
        "method",
    ]
    broken = analyse("app/broken.py", b"def (:\n")
    assert (broken.parse_status, broken.symbols, broken.public_signature_hash) == (
        "error",
        (),
        None,
    )
    assert broken.error == "line 1: invalid syntax"


def test_script_symbols() -> None:
    assert table("web/src/Button.tsx", SCRIPT) == [
        ("module", "web.src.Button", 1, 49),
        ("component", "web.src.Button.Button", 6, 11),  # `inner` is local
        ("hook", "web.src.Button.useAuth", 13, 15),
        ("constant", "web.src.Button.MAX_RETRIES", 17, 17),  # `config` is a plain value
        ("function", "web.src.Button.double", 19, 19),
        ("class", "web.src.Button.OrderService", 21, 39),
        ("method", "web.src.Button.OrderService.constructor", 23, 25),
        ("method", "web.src.Button.OrderService.create", 27, 32),  # not `foo` in its array
        ("method", "web.src.Button.OrderService.handleClick", 34, 36),
        ("method", "web.src.Button.OrderService.name", 38, 38),
        ("interface", "web.src.Button.Props", 41, 43),
        ("type", "web.src.Button.Id", 45, 45),
        ("type", "web.src.Button.Shape", 46, 48),
        ("type", "web.src.Button.Color", 49, 49),
    ]
    facts = analyse("web/src/Button.tsx", SCRIPT)
    by_name = {s.name: s for s in facts.symbols}
    assert by_name["Button"].docstring == "The button."
    assert by_name["Button"].signature == "export function Button(props: Props)"
    assert by_name["Button"].metadata == {"exported": True}
    assert by_name["useAuth"].signature == "export const useAuth = (token: string): Auth =>"
    assert by_name["OrderService"].metadata == {"exported": True, "default": True}
    assert by_name["create"].metadata == {"async": True}
    assert by_name["name"].metadata == {"static": True}
    # In a .ts file a capitalised function is a function, not a component.
    assert [k for k, *_ in table("web/src/make.ts", b"export function Make() {}\n")] == [
        "module",
        "function",
    ]


def test_mask_blanks_literals_and_keeps_offsets() -> None:
    src = 'a = "x{"; // {\nb = /[}]/g; c = `t ${ {d: 1}.d } {`; /* { */ e = 1\n'
    masked = mask(src)
    assert len(masked) == len(src)
    assert masked.count("\n") == src.count("\n")
    assert masked.count("{") == masked.count("}") == 1  # only the object inside ${…}
    assert "e = 1" in masked


def test_classification() -> None:
    assert not analyse("node_modules/x/index.js", b"function a() {}").indexed
    lock = analyse("package-lock.json", b"{}")
    assert (lock.is_generated, lock.indexed) == (True, False)
    assert analyse("dist/app.min.js", b"x").is_generated
    binary = analyse("img/logo.png", b"\x89PNG\r\n\x00\x00")
    assert (binary.indexed, binary.line_count, binary.parse_status) == (False, 0, "skipped")
    docs = analyse("docs/guide.md", b"# Guide\n")
    assert (docs.language, docs.indexed, docs.parse_status, docs.symbols) == (
        "markdown",
        True,
        "skipped",
        (),
    )
    assert analyse("AGENTS.md", b"# Rules\n").is_instruction_file
    assert analyse("web/src/a.spec.ts", b"").is_test
    big = analyse("data/dump.sql", None, size=9_000_000, blob="ab" * 20)
    assert (big.indexed, big.size_bytes, big.content_sha256) == (
        False,
        9_000_000,
        blob_marker("ab" * 20),
    )
    assert parseable("app/x.py")
    assert parseable("web/a.tsx")
    assert not parseable("vendor/lib.py")
    assert not parseable("README.md")
    assert module_name("app/__init__.py") == "app"
    assert module_name("web/src/index.ts") == "web.src"
    assert module_name("user.service.ts") == "user.service"


def test_ranking() -> None:
    q = "OrderService"
    assert score(q, "OrderService", "app.orders.OrderService") == 0.7
    assert score("app.orders.OrderService", "OrderService", "app.orders.OrderService") == 1.0
    assert score("OrderService.create", "create", "app.orders.OrderService.create") == 0.85
    assert score("orderservice", "OrderService", "app.x.OrderService") == 0.65
    assert score("Order", "OrderService", "app.x.OrderService") == 0.4
    assert score("Service", "OrderService", "app.x.OrderService") == 0.3
    assert score("reserve stock", "create", "app.x.create", ("Reserve the stock.",)) == 0.2
    assert score("refund", "create", "app.x.create", ("Reserve the stock.",)) == 0.0


def test_name_status_parsing() -> None:
    out = b"M\x00app/a.py\x00A\x00app/b c.py\x00D\x00old.py\x00T\x00link\x00"
    assert _name_status(out) == (["app/a.py", "app/b c.py", "link"], ["old.py"])
    assert _name_status(b"") == ([], [])
