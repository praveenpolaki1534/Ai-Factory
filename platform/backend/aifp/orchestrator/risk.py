"""What a planned task touches that is costly to get wrong (V9, 08 §B2).

A review is chosen by risk, not by the planner's size estimate: a ten-line change to a
permission check deserves a reviewer more than a two-hundred-line list screen. This module is
the deterministic classifier behind that choice. It reads what the plan already says about a
task (the paths it owns, its type, its title and spec, and the text of the requirements it
implements) and names the risk classes it falls in:

- ``authentication``: sign-in, sessions, passwords, tokens that prove who the caller is;
- ``permissions``: roles and what each may see or change;
- ``payments``: money: prices, charges, invoices, refunds, subscriptions;
- ``data_change``: deleting stored data, or changing or moving data that already exists;
- ``files``: uploads and downloads;
- ``secrets``: secrets, keys and cryptography;
- ``external_calls``: calls out of the application (webhooks, third-party APIs, email, SMS).

No model is asked: the words are matched as whole words in the text and as whole segments of
the paths, so ``author.py`` is not authentication and ``tokens.css`` is not a credential. A
match errs towards a review (a wasted small review is cheaper than an unreviewed
authorization bug); a task nothing matches keeps today's rule, a review when it is sized
medium or large.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from itertools import pairwise

# The classes in the order a reviewer is told about them: the most costly first. The weight
# orders reviews when the plan's task limit cannot fit them all (the lowest are dropped first).
RISK_CLASSES: tuple[str, ...] = (
    "authentication",
    "permissions",
    "payments",
    "secrets",
    "data_change",
    "files",
    "external_calls",
)
WEIGHTS: dict[str, int] = {
    "authentication": 5,
    "permissions": 5,
    "payments": 5,
    "secrets": 4,
    "data_change": 4,
    "files": 3,
    "external_calls": 2,
}
LABELS: dict[str, str] = {
    "authentication": "authentication and sessions",
    "permissions": "permissions and roles",
    "payments": "payments and money",
    "secrets": "secrets and cryptography",
    "data_change": "deleting or migrating existing data",
    "files": "file upload and download",
    "external_calls": "calls to external services",
}
# What the reviewer is told to look hardest at, one line per class.
FOCUS: dict[str, str] = {
    "authentication": "who the caller is: every way in is checked, sessions and tokens expire "
    "and cannot be forged, failures do not say which part was wrong",
    "permissions": "what the caller may do: every route and query checks the role and the "
    "owner, on the server, including the routes the screens do not link to",
    "payments": "the money: amounts are computed on the server in whole minor units, a retry "
    "cannot charge twice, and every state change is recorded",
    "secrets": "the secrets: none in code, logs or responses, comparisons in constant time, "
    "standard algorithms with current parameters",
    "data_change": "the stored data: what is deleted or rewritten is exactly what was meant, "
    "the change can be run twice, and rows of other owners are untouched",
    "files": "the files: type and size are limited, the stored name and path are the "
    "server's, and a download checks who asks",
    "external_calls": "the calls out: each has a timeout, a failure is handled, the address "
    "cannot be chosen by the user, and what arrives is checked before use",
}


# Whole path segments (split on separators and camelCase, lower case, plural "s" dropped).
def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_PATH_WORDS: dict[str, frozenset[str]] = {
    "authentication": _words(
        "auth authentication login logout signin signup session oauth oauth2 oidc sso saml jwt "
        "password passwd mfa totp 2fa otp registration credential"
    ),
    "permissions": _words(
        "permission rbac acl role policy policie authorization authz guard admin privilege "
        "entitlement"
    ),
    "payments": _words(
        "payment billing invoice checkout stripe paypal braintree adyen subscription refund "
        "payout wallet ledger pricing price charge tax coupon discount"
    ),
    "secrets": _words(
        "secret crypto cryptography encrypt encryption decrypt cipher hmac signing signature "
        "certificate cert kms vault apikey keystore hashing"
    ),
    "data_change": _words(
        "backfill purge retention datamigration gdpr erasure anonymize anonymise prune"
    ),
    "files": _words("upload download attachment multipart presign presigned blob s3"),
    "external_calls": _words(
        "webhook integration connector smtp mailer email sms twilio sendgrid slack httpclient "
        "thirdparty"
    ),
}
# Whole words or phrases in the title, the spec and the requirements' text.
_TEXT: dict[str, re.Pattern[str]] = {
    "authentication": re.compile(
        r"\b(authenticat\w*|log[- ]?in|log[- ]?out|sign[- ]?in|sign[- ]?up|sign[- ]?out|"
        r"passwords?|user sessions?|session (cookies?|expiry|management|timeouts?)|"
        r"oauth2?|oidc|sso|saml|jwts?|mfa|2fa|two[- ]factor|"
        r"(access|refresh|bearer|reset|session) tokens?|magic links?|credentials?)\b"
    ),
    "permissions": re.compile(
        r"\b(permissions?|authori[sz]\w*|access control|rbac|role[- ]based|privileges?|"
        r"(user|admin|member|team|staff) roles?|roles? (of|and|may|can|check)|admin[- ]only|"
        r"only (an? )?(admins?|owners?|managers?)|tenant isolation|row[- ]level security)\b"
    ),
    "payments": re.compile(
        r"\b(payments?|pay(s|ing)? (by|with|for)|billing|invoic\w+|checkout|stripe|paypal|"
        r"subscriptions?|refunds?|payouts?|wallets?|ledgers?|pric(e|es|ing)|charg(es|ed|ing)|"
        r"charge (the|a|each|every)|money|currenc(y|ies)|tax(es)?|coupons?|discounts?|"
        r"credit cards?|account balances?)\b"
    ),
    "secrets": re.compile(
        r"\b(secrets?|encrypt\w*|decrypt\w*|cryptograph\w*|ciphers?|hmac|hash(ed|ing)|"
        r"sign(s|ed|ing)? (the|a|each|every|with)|signatures?|certificates?|api[- ]keys?|"
        r"private keys?|kms|vault)\b"
    ),
    "data_change": re.compile(
        r"\b(hard[- ]delet\w+|bulk[- ]delet\w+|delet\w+ (all|every|the (user|account|"
        r"organi[sz]ation|project|tenant|workspace)|accounts?|existing)|"
        r"account deletion|purg\w+|truncat\w+|wip(e|es|ed|ing)|eras\w+|"
        r"drop(s|ped|ping)? (the |a )?(table|column|index)s?|cascad\w+|backfill\w*|"
        r"data migrations?|migrat\w+ (the |all )?(existing|stored|old|legacy|production) "
        r"(data|rows|records)|existing (data|rows|records)|anonymi[sz]\w+|retention|gdpr)\b"
    ),
    "files": re.compile(
        r"\b(uploads?|uploaded|uploading|downloads?|downloaded|downloading|attachments?|"
        r"multipart|presigned|file storage|avatars?|imports? (a |an |the )?(csv|file|excel)\w*|"
        r"exports? (a |an |the |to )?(csv|file|pdf|excel|zip)\w*)\b"
    ),
    "external_calls": re.compile(
        r"\b(webhooks?|third[- ]party|external (apis?|services?|calls?|systems?|providers?)|"
        r"smtp|send(s|ing)? (an? |the )?(e-?mails?|sms|notifications?)|sms|twilio|sendgrid|"
        r"slack|callback urls?|outbound|http client|calls? (the|an) (\w+ )?api)\b"
    ),
}
_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SEPARATORS = re.compile(r"[^A-Za-z0-9]+")
# A schema migration that changes what is already there, as its spec words it.
_ALTERS = re.compile(
    r"\b(alter\w*|renam\w+|drop\w*|backfill\w*|existing|convert\w*|chang\w+ the type|"
    r"not null|data migrations?)\b"
)


def path_words(paths: Iterable[str]) -> frozenset[str]:
    """The words of the paths: segments split on separators and camelCase, lower case, with a
    plural ``s`` dropped, and each pair of neighbours joined (``api_key`` is also ``apikey``)."""
    words: set[str] = set()
    for path in paths:
        parts = [p.lower() for p in _SEPARATORS.split(_CAMEL.sub(" ", path)) if p]
        singular = [p[:-1] if len(p) > 3 and p.endswith("s") else p for p in parts]
        words.update(singular)
        words.update(a + b for a, b in pairwise(singular))
    return frozenset(words)


def classify(
    *,
    task_type: str,
    title: str,
    spec: str,
    owned_paths: Sequence[str],
    requirement_text: str = "",
) -> tuple[str, ...]:
    """The risk classes of a task, in :data:`RISK_CLASSES` order (empty when none)."""
    words = path_words(owned_paths)
    text = f"{title}\n{spec}\n{requirement_text}".lower()
    found = {
        name
        for name in RISK_CLASSES
        if words & _PATH_WORDS[name] or _TEXT[name].search(text) is not None
    }
    # A schema migration that alters what exists changes stored data, whatever it calls it.
    if task_type == "implement_db_migration" and _ALTERS.search(text):
        found.add("data_change")
    return tuple(name for name in RISK_CLASSES if name in found)


def score(classes: Sequence[str]) -> tuple[int, int]:
    """How costly a mistake is: the heaviest class, then how many classes."""
    return (max((WEIGHTS.get(c, 0) for c in classes), default=0), len(classes))


def requirement_texts(
    keys: Sequence[str], texts: Mapping[str, str] | None, *, limit: int = 4000
) -> str:
    """The text of the requirements a task implements, for :func:`classify`."""
    if not texts:
        return ""
    return "\n".join(texts[k] for k in keys if k in texts)[:limit]


def focus(classes: Sequence[str]) -> str:
    """The lines a review task's spec carries: why it is reviewed and what to look hardest at."""
    if not classes:
        return ""
    lines = ["Risk areas (look hardest here): " + ", ".join(LABELS[c] for c in classes) + "."]
    lines += [f"- {LABELS[c]}: {FOCUS[c]}." for c in classes]
    return "\n".join(lines)
