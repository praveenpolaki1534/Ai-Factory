"""Full-text search over file contents (G-19): the chunks the index keeps and how a query
matches them.

**Why a tsvector and not trigrams.** A trigram index answers any substring, but on file contents
it is several times the size of the text and every match is rechecked against the row; a
``tsvector`` is a fraction of the text, answers in the index and ranks. What an agent looks for
in a large repository is words: an identifier, an error message, a configuration key, a route.
The literal-substring case stays with ``fs.search``, which reads the worktree.

**What is indexed.** Every file the indexer marks ``indexed`` (text, not vendored, not generated,
at most :data:`aifp.indexing.extract.MAX_PARSE_BYTES`; secret files are never read at all), cut
into chunks of at most :data:`CHUNK_LINES` lines and :data:`CHUNK_CHARS` characters. A line
longer than :data:`LINE_CHARS` is cut (minified text), and a file gives at most
:data:`MAX_CHUNKS` chunks: its head is searchable, its tail is not, and the file's row says so
nowhere else, so the caps are deliberately generous. Issued credentials are hidden before a
chunk is stored (:func:`aifp.security.injection_scan.redact_issued`): the index never holds a
key that was committed by mistake.

**Words.** The database builds each chunk's ``tsvector`` with the ``simple`` configuration (no
stemming, no stop words: ``if`` and ``for`` are code) over the text with every run of
characters that are not ASCII letters or digits replaced by a space, so
``order_service.create`` is the words ``order``, ``service`` and ``create``, whatever the text
parser would have made of the dots. (ASCII only, so the split does not depend on the database's
locale; a word in another script is not searchable here and stays with ``fs.search``.)
:func:`terms` cuts a query the same way; each term matches as a prefix (``order`` finds
``orders`` and ``orderService``), and all terms must be in the chunk.

**The line.** A hit names one line: the chunk's line with the most query terms
(:func:`best_line`), which is also how changed files of the worktree are searched without the
index, so both kinds of result rank on one scale (:func:`score`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from aifp.security.injection_scan import redact_issued

CHUNK_LINES = 40
CHUNK_CHARS = 4000
LINE_CHARS = 400
MAX_CHUNKS = 600  # per file: 24,000 lines of ordinary code
MAX_TERMS = 8
SNIPPET_CHARS = 240
_WORD = re.compile(r"[A-Za-z0-9]+")


@dataclass(frozen=True, slots=True)
class Chunk:
    start_line: int
    end_line: int
    content: str


@dataclass(frozen=True, slots=True)
class Hit:
    line: int
    text: str
    score: float


def chunks(text: str) -> tuple[Chunk, ...]:
    """``text`` as index chunks: consecutive lines, never more than the caps. Blank chunks (a
    run of empty lines) are left out; line numbers are the file's, starting at 1."""
    text, _, _ = redact_issued(text) if text else (text, 0, [])
    out: list[Chunk] = []
    held: list[str] = []
    start, size = 1, 0

    def close(end: int) -> None:
        nonlocal held, size
        body = "\n".join(held)
        if body.strip():
            out.append(Chunk(start, end, body))
        held, size = [], 0

    number = 0
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw[:LINE_CHARS]
        if held and (len(held) >= CHUNK_LINES or size + len(line) + 1 > CHUNK_CHARS):
            close(number - 1)
            if len(out) >= MAX_CHUNKS:
                return tuple(out)
            start = number
        if not held:
            start = number
        held.append(line)
        size += len(line) + 1
    if held:
        close(number)
    return tuple(out[:MAX_CHUNKS])


def terms(query: str) -> list[str]:
    """The query's words, lower case, in order, without repeats; at most :data:`MAX_TERMS`."""
    seen: list[str] = []
    for word in _WORD.findall(query.lower()):
        if word not in seen:
            seen.append(word)
    return seen[:MAX_TERMS]


def tsquery(wanted: list[str]) -> str:
    """``to_tsquery('simple', ...)`` text for the terms: every one, each as a prefix. The terms
    are letters and digits only (:func:`terms`), so nothing in them is query syntax."""
    return " & ".join(f"{word}:*" for word in wanted)


def _matched(line: str, wanted: list[str]) -> int:
    words = _WORD.findall(line.lower())
    return sum(1 for term in wanted if any(word.startswith(term) for word in words))


def matches(content: str, wanted: list[str]) -> bool:
    """True when every term is in ``content`` as a word or the start of one: what the database's
    query decides for an indexed chunk, decided here for text read from the worktree."""
    words = set(_WORD.findall(content.lower()))
    return bool(wanted) and all(any(word.startswith(term) for word in words) for term in wanted)


def best_line(content: str, start_line: int, query: str, wanted: list[str]) -> Hit | None:
    """The line of a matching chunk to show: the one with the most query terms, a line holding
    the query as written first, the earliest on a tie. None when no line has any term."""
    phrase = query.strip().lower()
    best: tuple[float, int, str] | None = None
    for offset, line in enumerate(content.split("\n")):
        found = _matched(line, wanted)
        if not found:
            continue
        value = score(found, len(wanted), exact=bool(phrase) and phrase in line.lower())
        if best is None or value > best[0]:
            best = (value, start_line + offset, line)
    if best is None:
        return None
    return Hit(best[1], best[2].strip()[:SNIPPET_CHARS], best[0])


def score(found: int, wanted: int, *, exact: bool) -> float:
    """A hit's rank: the share of the query's terms on its line, and 1.0 more when the line
    holds the query as written (the difference between a definition and a passing mention)."""
    return round((found / wanted if wanted else 0.0) + (1.0 if exact else 0.0), 4)
