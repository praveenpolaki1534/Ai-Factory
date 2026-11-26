"""Sections, item drafts and evidence of a transformation dossier (18 §4). Pure: no I/O.

**Sections** are the dossier's chapters, in the order they are written. Each names the task type
and role that writes it, the sections it reads, the prefix of its item keys and the depths that
include it (18 §4.1).

**Evidence** (18 §2 decision 4). Every item carries a list of entries, each of one class:

- ``code``: a file and line of the analysed commit (``app/Policies/PostPolicy.php:10-12``);
- ``runtime``: a recorded golden case or a screenshot of the running source;
- ``web``: a page the research step fetched, with its URL, the quoted passage and the date;
- ``client``: an answer the person gave (the business context, or a question's answer);
- ``assumption``: nothing above; said openly.

An item's **basis** is the strongest class it has. "Verified" means ``code`` or ``runtime``. A
figure (a price, a demand number, a saving) is fact only with ``web`` or ``client`` evidence:
:func:`unsupported_figures` names the ones without.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

Depth = Literal["quick", "standard", "deep"]
DEPTHS: tuple[Depth, ...] = ("quick", "standard", "deep")
ItemClass = Literal["existing", "mandatory", "improvement", "future"]
CLASSES: tuple[ItemClass, ...] = ("existing", "mandatory", "improvement", "future")
Status = Literal["proposed", "approved", "rejected", "deferred"]
STATUSES: tuple[Status, ...] = ("proposed", "approved", "rejected", "deferred")
Origin = Literal["deterministic", "model", "person"]
# Strongest first.
EVIDENCE_CLASSES = ("code", "runtime", "web", "client", "assumption")
VERIFIED = frozenset({"code", "runtime"})
FIGURE_BASIS = frozenset({"web", "client"})

MAX_TITLE = 300
MAX_BODY = 20_000
MAX_EVIDENCE = 12
MAX_QUOTE = 600
KEY = re.compile(r"^[A-Z]{2}(-[A-Za-z0-9]+)+$")
_CODE_REF = re.compile(r"^(?P<path>[^\s:]+(?:\.[A-Za-z0-9]+)?):(?P<first>\d+)(?:-(?P<last>\d+))?$")


@dataclass(frozen=True, slots=True)
class Section:
    key: str
    title: str
    prefix: str  # of its items' keys: RE-012, ST-direct
    task_type: str
    role: str
    reads: tuple[str, ...]  # the sections it is written from
    depths: tuple[Depth, ...]
    summary: str


SECTIONS: tuple[Section, ...] = (
    Section(
        "reverse_engineering", "Reverse engineering", "RE", "reverse_engineer", "migration", (),
        DEPTHS,
        "What the application is and does, read from its code: purpose, modules, business rules, "
        "roles, data, integrations, technical debt and risks.",
    ),
    Section(
        "business_analysis", "Business analysis", "BA", "business_analysis",
        "requirements_analyst", ("reverse_engineering",), DEPTHS,
        "The workflows as they are today, where they cost people time, the current requirements "
        "and what is verified, assumed or missing.",
    ),
    Section(
        "research", "Research and development", "RD", "market_research", "research",
        ("reverse_engineering", "business_analysis"), ("standard", "deep"),
        "Standards, competing products, alternative approaches and opportunities, each with its "
        "source.",
    ),
    Section(
        "compliance", "Security and compliance", "SC", "compliance_review", "security",
        ("reverse_engineering",), ("standard", "deep"),
        "Security risks of the application as it is, and what the client's regimes require of "
        "the target.",
    ),
    Section(
        "architecture", "Architecture options", "AR", "architecture_options", "architect",
        ("reverse_engineering", "business_analysis", "research", "compliance"), DEPTHS,
        "The target architecture for each strategy, the module boundaries and whether any "
        "module should become a service.",
    ),
    Section(
        "process", "Process simplification", "PR", "process_redesign", "innovation",
        ("business_analysis", "research"), ("standard", "deep"),
        "Each workflow as it is against a simpler one: steps removed, work automated, what is "
        "gained and what could go wrong.",
    ),
    Section(
        "opportunities", "Services and monetization", "OP", "opportunities", "innovation",
        ("reverse_engineering", "architecture", "research"), ("standard", "deep"),
        "Capabilities that could stand alone as a service or a product, with customers, "
        "pricing, demand, effort and risks.",
    ),
    Section(
        "cost", "Cost", "CO", "cost_model", "cost_analyst",
        ("research", "compliance", "architecture", "process", "opportunities"), DEPTHS,
        "What each strategy costs to build and to run, and what each recommendation saves.",
    ),
    Section(
        "strategy", "Implementation strategies", "ST", "strategy", "strategist",
        ("reverse_engineering", "business_analysis", "research", "compliance", "architecture",
         "process", "opportunities", "cost"),
        DEPTHS,
        "The ways to carry out the transformation, compared, and the one recommended.",
    ),
    Section(
        "roadmap", "Product roadmap", "RM", "strategy", "strategist", ("strategy",),
        ("standard", "deep"),
        "The next ten years in four horizons: concrete in the first year, scenarios after it.",
    ),
    Section(
        "requirements", "Product requirements", "RQ", "write_prd", "requirements_analyst",
        ("reverse_engineering", "business_analysis",
            "research", "compliance", "architecture", "process",
         "opportunities", "strategy", "roadmap"),
        DEPTHS,
        "The product requirements document: existing behaviour, what the migration needs, the "
        "improvements chosen and the optional future.",
    ),
    Section(
        "prototype", "Prototype", "UI", "prototype_spec", "uiux",
        ("reverse_engineering", "process", "requirements"), ("standard", "deep"),
        "The proposed application as a clickable prototype, beside the application as it is.",
    ),
)  # fmt: skip
BY_KEY: dict[str, Section] = {s.key: s for s in SECTIONS}
ORDER: tuple[str, ...] = tuple(s.key for s in SECTIONS)


def sections_for(depth: str, built: Iterable[str] | None = None) -> tuple[Section, ...]:
    """The sections a dossier of ``depth`` has, in order; with ``built``, only those."""
    chosen = [s for s in SECTIONS if depth in s.depths]
    if built is not None:
        wanted = set(built)
        chosen = [s for s in chosen if s.key in wanted]
    return tuple(chosen)


def dependants(section: str, among: Iterable[str]) -> list[str]:
    """Every section of ``among`` written, directly or through others, from ``section``."""
    present = [k for k in ORDER if k in set(among)]
    reached: set[str] = {section}
    for key in present:  # ORDER is topological: a section comes after everything it reads
        if key not in reached and reached & set(BY_KEY[key].reads):
            reached.add(key)
    return [k for k in present if k in reached and k != section]


@dataclass(slots=True)
class Draft:
    """An item as a section's writer proposes it, before it is stored."""

    key: str
    kind: str
    title: str
    body_md: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    confidence: float | None = None
    item_class: ItemClass = "existing"
    origin: Origin = "model"
    depends_on: list[str] = field(default_factory=list)

    def content_hash(self) -> str:
        """What a person decided on: a regenerated item with the same hash keeps its decision."""
        return content_hash(self.kind, self.title, self.body_md, self.data, self.item_class)


def content_hash(
    kind: str, title: str, body_md: str, data: Mapping[str, Any], item_class: str
) -> str:
    return digest(
        {"kind": kind, "title": title, "body": body_md, "data": data, "class": item_class}
    )


def digest(value: Any) -> str:
    """A stable SHA-256 of JSON-like ``value`` (sorted keys): a section's inputs, an item."""
    text = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def slug_key(prefix: str, *parts: str) -> str:
    """``RE-MOD-posts`` from a prefix and name parts; only what a key may hold is kept."""
    cleaned = [re.sub(r"[^A-Za-z0-9]+", "", p) for p in parts]
    cleaned = [c[:30] for c in cleaned if c]
    return "-".join([prefix, *cleaned]) if cleaned else f"{prefix}-item"


def number_keys(prefix: str, count: int, taken: Iterable[str] = ()) -> list[str]:
    """``count`` new keys ``<prefix>-001`` … that are not among ``taken``."""
    used = set(taken)
    keys: list[str] = []
    n = 1
    while len(keys) < count:
        key = f"{prefix}-{n:03d}"
        if key not in used:
            keys.append(key)
            used.add(key)
        n += 1
    return keys


# --- evidence ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Allowed:
    """What a section's writer was shown, so its citations can be checked: the files of the
    commit with their line counts, the research sources by id, the golden cases and the
    client's answers by key."""

    files: Mapping[str, int] = field(default_factory=dict)  # path -> lines (0: not counted)
    # The exact references the writer was shown for files whose lines it did not see. A line
    # number in such a file stands only when it is one of these: it cannot be made up.
    refs: frozenset[str] = frozenset()
    sources: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)  # id -> source
    runtime: frozenset[str] = frozenset()
    client: frozenset[str] = frozenset()


def code_ref(ref: str, files: Mapping[str, int], refs: frozenset[str] = frozenset()) -> str | None:
    """``ref`` as ``path:line`` or ``path:first-last`` when the commit has that file and the
    lines are inside it; None otherwise. A bare path the commit has is kept as it is. In a
    file whose lines the writer did not see, a line reference stands only when it is one of
    ``refs`` (the references it was shown)."""
    ref = ref.strip().strip("`")
    if ref in files or ref in refs:
        return ref
    match = _CODE_REF.match(ref)
    if match is None:
        return None
    path = match["path"]
    if path not in files:
        return None
    first = int(match["first"])
    last = int(match["last"] or first)
    lines = files[path]
    if first < 1 or last < first or (lines and last > lines):
        return None
    if not lines and refs:
        return path  # the file is real, the lines unchecked: cite the file only
    return ref


def clean_evidence(
    entries: Sequence[Mapping[str, Any]] | None, allowed: Allowed
) -> tuple[list[dict[str, Any]], list[str]]:
    """The entries that stand, and why each of the others was dropped.

    A ``code`` entry must point into a file the writer was shown; a ``web`` entry must name a
    fetched source, whose URL, title and date are taken from the source (never from the model);
    ``runtime`` and ``client`` entries must name a known case or answer. An ``assumption`` always
    stands. Nothing a model wrote can make an entry look stronger than what the platform holds.
    """
    kept: list[dict[str, Any]] = []
    dropped: list[str] = []
    seen: set[tuple[str, str]] = set()
    for raw in entries or []:
        kind = str(raw.get("class") or "").strip()
        ref = str(raw.get("ref") or "").strip()
        note = str(raw.get("note") or "").strip()[:MAX_QUOTE]
        entry: dict[str, Any] | None = None
        if kind == "code":
            found = code_ref(ref, allowed.files, allowed.refs)
            if found is not None:
                entry = {"class": "code", "ref": found}
        elif kind == "web":
            source = allowed.sources.get(ref)
            if source is not None:
                entry = {
                    "class": "web",
                    "ref": ref,
                    "url": str(source.get("url") or ""),
                    "title": str(source.get("title") or "")[:200],
                    "quote": str(source.get("quote") or "")[:MAX_QUOTE],
                    "retrieved_at": str(source.get("retrieved_at") or ""),
                }
        elif kind == "runtime":
            if ref in allowed.runtime:
                entry = {"class": "runtime", "ref": ref}
        elif kind == "client":
            if ref in allowed.client:
                entry = {"class": "client", "ref": ref}
        elif kind == "assumption":
            entry = {"class": "assumption", "ref": ref[:200] or "stated without evidence"}
        if entry is None:
            dropped.append(f"{kind or 'unknown'}:{ref[:120]}")
            continue
        if note and kind != "web":
            entry["note"] = note
        identity = (entry["class"], entry["ref"])
        if identity in seen:
            continue
        seen.add(identity)
        kept.append(entry)
        if len(kept) >= MAX_EVIDENCE:
            break
    return kept, dropped


def basis(evidence: Sequence[Mapping[str, Any]] | None) -> str:
    """The strongest evidence class among ``evidence``; ``assumption`` when there is none."""
    classes = {str(e.get("class")) for e in evidence or []}
    for name in EVIDENCE_CLASSES:
        if name in classes:
            return name
    return "assumption"


def capped_basis(evidence: Sequence[Mapping[str, Any]] | None, data: Mapping[str, Any]) -> str:
    """An item's basis as it is shown: its strongest evidence class, but never stronger than
    ``data["basis_cap"]``. A claim about the world outside the code (what a regime requires, what
    a competitor offers) may cite the code it was judged against and still be an assumption."""
    found = basis(evidence)
    cap = data.get("basis_cap")
    if cap in EVIDENCE_CLASSES and EVIDENCE_CLASSES.index(cap) > EVIDENCE_CLASSES.index(found):
        return str(cap)
    return found


def is_verified(evidence: Sequence[Mapping[str, Any]] | None) -> bool:
    return basis(evidence) in VERIFIED


def ensure_basis(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """``evidence``, or one ``assumption`` entry when nothing stood: an item is never shown as
    if it rested on something."""
    return evidence or [{"class": "assumption", "ref": "stated without evidence"}]


# The fields of an item's ``data`` that are figures a client could act on.
FIGURE_FIELDS = ("price", "pricing", "market_size", "demand", "saving", "savings", "revenue",
                 "cost_usd", "cost_range", "roi")  # fmt: skip


def unsupported_figures(
    data: Mapping[str, Any], evidence: Sequence[Mapping[str, Any]]
) -> list[str]:
    """The figure fields of ``data`` that have a value while the item has no ``web`` or
    ``client`` evidence: they are shown as assumptions (18 §2 decision 4)."""
    if {str(e.get("class")) for e in evidence} & FIGURE_BASIS:
        return []
    return [name for name in FIGURE_FIELDS if data.get(name) not in (None, "", [], {})]
