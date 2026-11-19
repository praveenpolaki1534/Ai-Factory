"""Spring Boot source into the AppModel (15 §5.2, static half; mapping catalogue 15 §7.4).

What is read, and from where:

- **Detection**: a ``pom.xml`` or ``build.gradle(.kts)`` with ``spring-boot-starter-web``; the
  Spring Boot version (the parent or plugin), the build tool, the dependencies.
- **Controllers** (``@RestController``, or ``@Controller`` with ``@ResponseBody``): the class's
  ``@RequestMapping`` prefix and each method's ``@Get/Post/Put/Patch/DeleteMapping`` or
  ``@RequestMapping(method = ...)``; ``@PathVariable``, ``@RequestBody`` with ``@Valid``.
- **Answers**: ``@ResponseStatus``, the return type (a list, a Spring Data ``Page``, ``void``),
  ``ResponseEntity`` calls (``ok``, ``created``, ``noContent``, ``notFound``,
  ``status(HttpStatus.X).body(Map.of(...))``), and the exceptions a method throws as the
  ``@RestControllerAdvice`` handlers (or the exception's own ``@ResponseStatus``) answer them.
- **Security**: the ``SecurityFilterChain``'s ``requestMatchers``/``antMatchers`` rules in order,
  evaluated against every endpoint (first match wins), with ``permitAll``, ``authenticated``,
  ``hasRole``/``hasAnyRole``/``hasAuthority``; method security (``@PreAuthorize``,
  ``@Secured``, ``@RolesAllowed``); the mechanism (HTTP Basic, form login, a JWT resource server)
  and the password encoder (BCrypt and its strength, the delegating ``{bcrypt}`` format).
- **JPA entities**: ``@Entity`` classes, table names (``@Table`` or Spring Boot's snake case
  naming), columns (``@Column`` names, lengths, precision, nullability), ``@Id`` and generation,
  ``@Enumerated`` (JPA's default is ORDINAL), ``@ManyToOne``/``@JoinColumn`` foreign keys,
  ``@OneToMany(mappedBy)``, unique constraints; the Spring Data repository queries of each
  entity; Flyway or Liquibase as framework tables.
- **Request DTOs** (classes and records) with Bean Validation; **jobs** (``@Scheduled``, with
  ``${...}`` resolved from the configuration, and message listeners); **configuration** from
  ``application.properties``/``application*.yml`` (``${ENV:default}`` placeholders).

Kotlin sources, WebFlux handlers and Thymeleaf pages are gaps, never guessed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from aifp.analysis.appmodel import AppModel, provenance
from aifp.analysis.source import Source, close_of, files, literal, load, snake, split_top

EXTRACTOR = "static_spring"
MAPPINGS = {
    "GetMapping": "GET",
    "PostMapping": "POST",
    "PutMapping": "PUT",
    "PatchMapping": "PATCH",
    "DeleteMapping": "DELETE",
}
HTTP_STATUS = {
    "CONTINUE": 100,
    "OK": 200,
    "CREATED": 201,
    "ACCEPTED": 202,
    "NO_CONTENT": 204,
    "MOVED_PERMANENTLY": 301,
    "FOUND": 302,
    "SEE_OTHER": 303,
    "NOT_MODIFIED": 304,
    "BAD_REQUEST": 400,
    "UNAUTHORIZED": 401,
    "FORBIDDEN": 403,
    "NOT_FOUND": 404,
    "METHOD_NOT_ALLOWED": 405,
    "CONFLICT": 409,
    "GONE": 410,
    "PRECONDITION_FAILED": 412,
    "UNSUPPORTED_MEDIA_TYPE": 415,
    "UNPROCESSABLE_ENTITY": 422,
    "TOO_MANY_REQUESTS": 429,
    "INTERNAL_SERVER_ERROR": 500,
    "NOT_IMPLEMENTED": 501,
    "SERVICE_UNAVAILABLE": 503,
}
_COLUMN_TYPES = {
    "Long": "integer",
    "long": "integer",
    "Integer": "integer",
    "int": "integer",
    "Short": "integer",
    "short": "integer",
    "Byte": "integer",
    "byte": "integer",
    "BigInteger": "integer",
    "String": "string",
    "Boolean": "boolean",
    "boolean": "boolean",
    "BigDecimal": "decimal",
    "Double": "float",
    "double": "float",
    "Float": "float",
    "float": "float",
    "LocalDate": "date",
    "LocalDateTime": "datetime",
    "Instant": "datetime",
    "Date": "datetime",
    "Timestamp": "datetime",
    "OffsetDateTime": "datetime",
    "ZonedDateTime": "datetime",
    "LocalTime": "time",
    "UUID": "uuid",
    "byte[]": "binary",
    "Duration": "interval",
}
_JSON_TYPES = {
    "integer": {"type": "integer"},
    "string": {"type": "string"},
    "boolean": {"type": "boolean"},
    "decimal": {"type": "number"},
    "float": {"type": "number"},
    "date": {"type": "string", "format": "date"},
    "datetime": {"type": "string", "format": "date-time"},
    "time": {"type": "string", "format": "time"},
    "uuid": {"type": "string", "format": "uuid"},
}
_PRIMITIVES = frozenset({"long", "int", "short", "byte", "boolean", "double", "float", "char"})
_COLLECTION = re.compile(r"^(?:List|Set|Collection|Iterable|Stream)<")
_MODIFIERS = re.compile(
    r"(public|protected|private|static|final|abstract|sealed|non-sealed|"
    r"default|synchronized|transient|volatile|native|strictfp)$"
)
SECRET = re.compile(r"(password|secret|key|token|credential)", re.I)
_PASSWORD_COLUMNS = frozenset(
    {
        "password",
        "password_hash",
        "passwordhash",
        "hashed_password",
        "encrypted_password",
        "password_digest",
    }
)
_NOT = object()


def _lit(text: str) -> str | None:
    """A Java string literal's value. Unlike PHP, ``"${x}"`` is plain text in Java (Spring
    resolves the placeholder later)."""
    m = re.fullmatch(r'\s*"((?:[^"\\]|\\.)*)"\s*', text)
    if m:
        return re.sub(r"\\(.)", r"\1", m.group(1))
    return literal(text)


# --- detection ---------------------------------------------------------------------------------


def detect(root: Path) -> dict[str, Any] | None:
    pom = root / "pom.xml"
    gradle = next(
        (root / n for n in ("build.gradle.kts", "build.gradle") if (root / n).is_file()), None
    )
    if pom.is_file():
        text = pom.read_text(encoding="utf-8", errors="replace")
        if "spring-boot-starter-web" not in text:
            return None
        parent = re.search(
            r"<parent>.*?<artifactId>spring-boot-starter-parent</artifactId>\s*"
            r"<version>([\d.]+)",
            text,
            re.S,
        )
        java = re.search(r"<java\.version>(\d+)", text)
        return {
            "stack": "spring",
            "language": "java",
            "version": parent.group(1).split(".")[0] if parent else None,
            "spring_boot": parent.group(1) if parent else None,
            "java": java.group(1) if java else None,
            "package_manager": "maven",
            "evidence": ["pom.xml"],
            "packages": sorted(set(re.findall(r"<artifactId>([\w.\-]+)</artifactId>", text))),
        }
    if gradle is not None:
        text = gradle.read_text(encoding="utf-8", errors="replace")
        if "spring-boot-starter-web" not in text:
            return None
        plugin = re.search(r"org\.springframework\.boot['\"]?\)?\s*version\s*['\"]([\d.]+)", text)
        return {
            "stack": "spring",
            "language": "kotlin" if (root / "src" / "main" / "kotlin").is_dir() else "java",
            "version": plugin.group(1).split(".")[0] if plugin else None,
            "spring_boot": plugin.group(1) if plugin else None,
            "package_manager": "gradle",
            "evidence": [gradle.name],
            "packages": sorted(
                set(re.findall(r"['\"][\w.\-]+:([\w.\-]+)(?::[\w.\-]+)?['\"]", text))
            ),
        }
    return None


# --- reading Java ------------------------------------------------------------------------------


@dataclass
class _Ann:
    name: str
    args: str
    start: int
    end: int

    def value(self, key: str | None = None) -> str | None:
        """The text of the named element, or of ``value`` / the single positional one."""
        for part in split_top(self.args):
            k, sep, v = part.partition("=")
            if sep and re.fullmatch(r"\s*\w+\s*", k) and not v.startswith("="):
                if k.strip() == (key or "value"):
                    return v.strip()
            elif key in (None, "value"):
                return part.strip()
        return None

    def strings(self, key: str | None = None) -> list[str]:
        """The string(s) of an element: ``"a"`` or ``{"a", "b"}``."""
        raw = self.value(key)
        if raw is None:
            return []
        raw = raw.strip()
        if raw.startswith("{") and raw.endswith("}"):
            return [v for v in (_lit(p) for p in split_top(raw[1:-1])) if v is not None]
        value = _lit(raw)
        return [value] if value is not None else []


_ANN = re.compile(r"@(?!interface\b)([A-Za-z_][\w.]*)")


def _annotations(src: Source) -> dict[int, _Ann]:
    """Every annotation of a file, by the index where it ends."""
    found: dict[int, _Ann] = {}
    text = src.text
    for m in _ANN.finditer(text):
        name = m.group(1).rsplit(".", 1)[-1]
        after = m.end()
        j = after
        while j < len(text) and text[j] in " \t":
            j += 1
        if j < len(text) and text[j] == "(":
            close = close_of(text, j)
            found[close + 1] = _Ann(name, text[j + 1 : close], m.start(), close + 1)
        else:
            found[after] = _Ann(name, "", m.start(), after)
    return found


def _leading(text: str, index: int, anns: dict[int, _Ann]) -> tuple[list[_Ann], int]:
    """The annotations written just before ``text[index]`` (over modifiers), and where they
    start."""
    out: list[_Ann] = []
    j = index
    while True:
        k = j
        while k > 0 and text[k - 1].isspace():
            k -= 1
        m = _MODIFIERS.search(text[max(0, k - 20) : k])
        if m and (k - len(m.group(1)) == 0 or not text[k - len(m.group(1)) - 1].isalnum()):
            j = k - len(m.group(1))
            continue
        if k in anns:
            out.append(anns[k])
            j = anns[k].start
            continue
        return list(reversed(out)), j


@dataclass
class _Member:
    name: str
    type: str
    anns: list[_Ann]
    start: int  # in the file
    params: str = ""
    body: str = ""
    body_start: int = 0
    end: int = 0

    def has(self, name: str) -> _Ann | None:
        return next((a for a in self.anns if a.name == name), None)


@dataclass
class _Class:
    name: str
    kind: str  # class | record | interface | enum
    anns: list[_Ann]
    header: str
    body: str
    body_start: int
    params: str | None
    src: Source
    start: int
    end: int
    fields: list[_Member] = field(default_factory=list)
    methods: list[_Member] = field(default_factory=list)

    def has(self, name: str) -> _Ann | None:
        return next((a for a in self.anns if a.name == name), None)

    def ref(self) -> str:
        return self.src.ref(self.start, self.end)


_DECL = re.compile(r"\b(class|record|interface|enum)\s+([A-Z]\w*)")
_FIELD = re.compile(r"([\w.]+(?:<[\w<>,?\s.\[\]]*>)?(?:\[\])?)\s+(\w+)\s*(=[^;]*)?;")
_METHOD = re.compile(r"(?:<[^>]*>\s*)?([\w.]+(?:<[\w<>,?\s.\[\]]*>)?(?:\[\])?)\s+(\w+)\s*\(")


def _classes(src: Source, anns: dict[int, _Ann]) -> list[_Class]:
    text = src.text
    found: list[_Class] = []
    for m in _DECL.finditer(text):
        before = text[max(0, m.start() - 1) : m.start()]
        if before and (before.isalnum() or before in "@."):
            continue
        params = None
        after = m.end()
        tail = re.compile(r"\s*(<[^>{]*>)?\s*(\()?").match(text, after)
        if tail and tail.group(2):
            close = close_of(text, tail.end() - 1)
            params = text[tail.end() : close]
            after = close + 1
        brace = text.find("{", after)
        if brace < 0:
            continue
        header = text[after:brace]
        if ";" in header:
            continue
        end = close_of(text, brace)
        lead, start = _leading(text, m.start(), anns)
        cls = _Class(
            m.group(2),
            m.group(1),
            lead,
            header,
            text[brace + 1 : end],
            brace + 1,
            params,
            src,
            start,
            end,
        )
        _members(cls, anns)
        found.append(cls)
    return found


def _depth_zero(body: str, index: int) -> bool:
    return body.count("{", 0, index) == body.count("}", 0, index)


def _members(cls: _Class, anns: dict[int, _Ann]) -> None:
    text = cls.src.text
    body, base = cls.body, cls.body_start
    for m in _METHOD.finditer(body):
        if not _depth_zero(body, m.start()) or m.group(1) in {"new", "return", "throw", "else"}:
            continue
        if m.group(2) in {"if", "for", "while", "switch", "catch", "synchronized"}:
            continue
        if m.group(2) == cls.name or _MODIFIERS.fullmatch(m.group(1)):
            continue  # a constructor
        open_ = base + m.end() - 1
        close = close_of(text, open_)
        rest = re.compile(r"\s*(?:throws\s+[\w.,\s]+)?\s*([{;])").match(text, close + 1)
        if rest is None:
            continue
        member = _Member(
            m.group(2), m.group(1).strip(), [], base + m.start(), params=text[open_ + 1 : close]
        )
        member.anns, member.start = _leading(text, base + m.start(), anns)
        if rest.group(1) == "{":
            body_open = rest.end() - 1
            body_close = close_of(text, body_open)
            member.body, member.body_start, member.end = (
                text[body_open + 1 : body_close],
                body_open + 1,
                body_close,
            )
        else:
            member.end = rest.end()
        cls.methods.append(member)
    for m in _FIELD.finditer(body):
        if not _depth_zero(body, m.start()) or m.group(1) in {
            "return",
            "throw",
            "package",
            "import",
            "new",
        }:
            continue
        line_start = body.rfind("\n", 0, m.start()) + 1
        prefix = body[line_start : m.start()]
        if "(" in prefix or "=" in prefix or "return" in prefix:
            continue
        if re.search(r"\bstatic\b", prefix):
            continue
        member = _Member(m.group(2), m.group(1).strip(), [], base + m.start())
        member.anns, member.start = _leading(text, base + m.start(), anns)
        if re.search(r"\btransient\b", prefix) or member.has("Transient"):
            continue
        cls.fields.append(member)


def _record_components(cls: _Class, anns: dict[int, _Ann]) -> list[_Member]:
    out: list[_Member] = []
    text = cls.src.text
    start = cls.src.text.find(cls.params or "", cls.start) if cls.params else -1
    for part in split_top(cls.params or ""):
        m = re.search(r"([\w.]+(?:<[\w<>,?\s.]*>)?(?:\[\])?)\s+(\w+)\s*$", part)
        if m is None:
            continue
        member = _Member(m.group(2), m.group(1), [], start)
        index = text.find(part, start) if start >= 0 else -1
        local = _annotations(Source(cls.src.path, part, part))
        member.anns = sorted(local.values(), key=lambda a: a.start)
        member.start = index
        out.append(member)
    return out


def _java_value(text: str) -> Any:
    """A Java literal, ``Map.of(...)`` or ``List.of(...)`` of literals, as JSON; else ``_NOT``."""
    text = text.strip()
    value = _lit(text)
    if value is not None:
        return value
    if re.fullmatch(r"-?\d+[lL]?", text):
        return int(text.rstrip("lL"))
    if re.fullmatch(r"-?\d*\.\d+[dDfF]?", text):
        return float(text.rstrip("dDfF"))
    if text in {"true", "false"}:
        return text == "true"
    if text == "null":
        return None
    m = re.fullmatch(r"(Map|List|Set)\s*\.\s*(?:<[^>]*>)?\s*of\s*\((.*)\)", text, re.S)
    if m:
        items = [_java_value(p) for p in split_top(m.group(2))]
        if any(i is _NOT for i in items):
            return _NOT
        if m.group(1) == "Map":
            if len(items) % 2 or not all(isinstance(k, str) for k in items[::2]):
                return _NOT
            return dict(zip(items[::2], items[1::2], strict=True))
        return items
    return _NOT


def _status(text: str | None) -> int | None:
    if not text:
        return None
    m = re.search(r"HttpStatus\.(\w+)", text)
    if m:
        return HTTP_STATUS.get(m.group(1))
    m = re.fullmatch(r"\s*(\d{3})\s*", text)
    return int(m.group(1)) if m else None


def _ant(pattern: str) -> re.Pattern[str]:
    """An Ant/MVC path pattern as a regex: ``/**`` any depth, ``*`` one segment."""
    out = ""
    i = 0
    while i < len(pattern):
        if pattern.startswith("/**", i):
            out += "(?:/.*)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "{":
            close = pattern.find("}", i)
            out += "[^/]+"
            i = close + 1 if close > 0 else len(pattern)
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + "/?$")


# --- the whole application ---------------------------------------------------------------------


@dataclass
class _Rule:
    methods: list[str]
    patterns: list[str] | None  # None: anyRequest()
    decision: str  # permitAll | authenticated | role | denyAll | other
    roles: list[str]
    text: str
    ref: str


class _Extraction:
    def __init__(self, root: Path, detected: dict[str, Any]) -> None:
        self.root = root
        self.detected = detected
        self.packages = set(detected.get("packages") or [])
        self.model = AppModel(stack=f"spring@{detected.get('version') or 'unknown'}")
        self.classes: dict[str, _Class] = {}
        self.sources: list[Source] = []
        self.anns: dict[str, dict[int, _Ann]] = {}
        self.handlers: dict[str, dict[str, Any]] = {}  # exception → {status, literal}
        self.invalid_status = 400
        self.rules: list[_Rule] = []
        self.policies: dict[str, str] = {}
        self.schemas: dict[str, str] = {}
        self.config: dict[str, Any] = {}
        self.unmapped: list[str] = []
        self.auth_scheme: str | None = None

    # -- reading ---------------------------------------------------------------------------

    def load(self) -> None:
        main = self.root / "src" / "main" / "java"
        if (self.root / "src" / "main" / "kotlin").is_dir():
            self.model.gap("src/main/kotlin", "Kotlin sources are not read", 0.6)
        for path in files(main if main.is_dir() else self.root, (".java",)):
            rel = path.relative_to(self.root).as_posix()
            if "/src/test/" in f"/{rel}":
                continue
            src = load(self.root, path)
            if src is None:
                continue
            self.sources.append(src)
            anns = _annotations(src)
            self.anns[src.path] = anns
            for cls in _classes(src, anns):
                self.classes.setdefault(cls.name, cls)

    def read_config(self) -> None:
        resources = self.root / "src" / "main" / "resources"
        if not resources.is_dir():
            return
        flat: dict[str, tuple[Any, str]] = {}
        for path in sorted(resources.glob("application*.properties")):
            rel = path.relative_to(self.root).as_posix()
            for n, line in enumerate(
                path.read_text(encoding="utf-8", errors="replace").splitlines(), 1
            ):
                key, sep, value = line.partition("=")
                if sep and key.strip() and not key.lstrip().startswith(("#", "!")):
                    flat.setdefault(key.strip(), (value.strip(), f"{rel}:{n}"))
        for path in sorted(
            [*resources.glob("application*.yml"), *resources.glob("application*.yaml")]
        ):
            rel = path.relative_to(self.root).as_posix()
            try:
                data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            except yaml.YAMLError:
                self.model.gap(rel, "a configuration file that is not valid YAML")
                continue

            def walk(prefix: str, value: Any, rel: str = rel) -> None:
                if isinstance(value, dict):
                    for k, v in value.items():
                        walk(f"{prefix}.{k}" if prefix else str(k), v)
                else:
                    flat.setdefault(prefix, (value, rel))

            walk("", data)
        for key, (value, ref) in flat.items():
            self.config[key] = value
            entry: dict[str, Any] = {
                "key": key,
                "secret": bool(SECRET.search(key)),
                "source_ref": ref,
            }
            placeholder = re.fullmatch(r"\$\{([\w.\-]+)(?::(.*))?\}", str(value))
            if placeholder:
                entry["env"] = placeholder.group(1)
                default = placeholder.group(2)
                if default and not entry["secret"]:
                    entry["default"] = default
            elif value is not None and not entry["secret"]:
                entry["default"] = value
            self.model.config.append(entry)

    def resolve(self, text: str) -> str:
        """``${clinic.reminder-cron}`` as the configuration gives it (or its default)."""

        def one(m: re.Match[str]) -> str:
            value = self.config.get(m.group(1))
            return str(value) if value is not None else (m.group(2) or m.group(0))

        return re.sub(r"\$\{([\w.\-]+)(?::([^}]*))?\}", one, text)

    # -- security --------------------------------------------------------------------------

    def security(self) -> None:
        everything = "\n".join(s.text for s in self.sources)
        if "spring-boot-starter-security" not in self.packages:
            return
        encoder: dict[str, Any] | None = None
        m = re.search(r"new\s+BCryptPasswordEncoder\s*\(\s*(\d*)", everything)
        if "createDelegatingPasswordEncoder" in everything:
            encoder = {
                "algorithm": "bcrypt",
                "format": "spring_delegating",
                "prefix": "{bcrypt}",
                "cost": 10,
            }
        elif m:
            encoder = {
                "algorithm": "bcrypt",
                "prefix": "$2a$",
                "cost": int(m.group(1)) if m.group(1) else 10,
            }
        else:
            for name, algorithm in (
                ("Argon2PasswordEncoder", "argon2"),
                ("Pbkdf2PasswordEncoder", "pbkdf2"),
                ("SCryptPasswordEncoder", "scrypt"),
            ):
                if name in everything:
                    encoder = {"algorithm": algorithm, "format": "spring"}
        kind = (
            "bearer_jwt"
            if "oauth2ResourceServer" in everything
            else "session"
            if "formLogin" in everything and "httpBasic" not in everything
            else "basic"
        )
        self.auth_scheme = f"AUTH-{kind.replace('_', '-')}"
        scheme: dict[str, Any] = {
            "id": self.auth_scheme,
            "kind": kind,
            "provenance": provenance(
                self.detected.get("evidence") or [], f"{EXTRACTOR}_security", 0.8
            ),
        }
        if "STATELESS" in everything:
            scheme["sessions"] = "stateless"
        if encoder:
            scheme["password_hash"] = encoder
        self.model.auth_schemes.append(scheme)
        chains = [s for s in self.sources if re.search(r"authorize(?:Http)?Requests\s*\(", s.text)]
        if not chains:
            self.model.gap(
                "(security)",
                "Spring Security without a SecurityFilterChain: Spring "
                "Boot's defaults (every request signed in) apply",
                0.6,
            )
            self.rules.append(_Rule([], None, "authenticated", [], "(Spring Boot default)", ""))
            return
        for src in chains:
            text = src.text
            for m in re.finditer(
                r"\.\s*(requestMatchers|antMatchers|mvcMatchers|anyRequest)\s*\(", text
            ):
                close = close_of(text, m.end() - 1)
                args = split_top(text[m.end() : close])
                decision = re.compile(r"\s*\.\s*(\w+)\s*\(").match(text, close + 1)
                if decision is None:
                    continue
                dclose = close_of(text, decision.end() - 1)
                dargs = [
                    v
                    for v in (_lit(a) for a in split_top(text[decision.end() : dclose]))
                    if v is not None
                ]
                methods = [a.split(".")[-1] for a in args if a.startswith("HttpMethod.")]
                patterns = (
                    None
                    if m.group(1) == "anyRequest"
                    else [v for v in (_lit(a) for a in args) if v is not None]
                )
                verb = decision.group(1)
                kind_of = (
                    "role"
                    if verb in {"hasRole", "hasAnyRole", "hasAuthority", "hasAnyAuthority"}
                    else verb
                    if verb in {"permitAll", "authenticated", "denyAll"}
                    else "other"
                )
                roles = [r.removeprefix("ROLE_") for r in dargs] if kind_of == "role" else []
                self.rules.append(
                    _Rule(
                        methods,
                        patterns,
                        kind_of,
                        roles,
                        " ".join(text[m.start() + 1 : dclose + 1].split()),
                        src.ref(m.start(), dclose),
                    )
                )

    def access(self, method: str, path: str) -> _Rule | None:
        sample = re.sub(r"\{[^}]+\}", "1", path)
        for rule in self.rules:
            if rule.methods and method not in rule.methods:
                continue
            if rule.patterns is None or any(_ant(p).match(sample) for p in rule.patterns):
                return rule
        return None

    def policy(self, key: str, rule: str, roles: list[str], ref: str) -> str:
        if key in self.policies:
            return self.policies[key]
        policy_id = self.model.new_id("POL", key)
        self.policies[key] = policy_id
        for role in roles:
            if not any(r["name"] == role for r in self.model.roles):
                self.model.roles.append({"id": self.model.new_id("ROLE", role), "name": role})
        self.model.policies.append(
            {
                "id": policy_id,
                "subject": None,
                "action": key,
                "rule": rule,
                "rule_lang": "spel",
                "roles": roles,
                "provenance": provenance([ref], f"{EXTRACTOR}_security", 0.85),
            }
        )
        return policy_id

    def method_security(self, anns: list[_Ann], ref: str) -> tuple[list[str], list[str]]:
        """Roles and policy IDs of ``@PreAuthorize``/``@Secured``/``@RolesAllowed``."""
        roles: list[str] = []
        policies: list[str] = []
        for ann in anns:
            if ann.name == "PreAuthorize":
                expression = _lit(ann.value() or "") or ann.args
                found = [
                    r.removeprefix("ROLE_")
                    for r in re.findall(r"'([\w]+)'", expression)
                    if re.search(r"has(Any)?(Role|Authority)", expression)
                ]
                roles += found
                policies.append(self.policy(expression, expression, found, ref))
            elif ann.name in {"Secured", "RolesAllowed"}:
                found = [r.removeprefix("ROLE_") for r in ann.strings()]
                roles += found
                policies.append(
                    self.policy(f"@{ann.name}({', '.join(found)})", f"@{ann.name}", found, ref)
                )
        return roles, policies

    # -- errors ----------------------------------------------------------------------------

    def advice(self) -> None:
        for cls in self.classes.values():
            if not (cls.has("RestControllerAdvice") or cls.has("ControllerAdvice")):
                continue
            for method in cls.methods:
                handler = method.has("ExceptionHandler")
                if handler is None:
                    continue
                names = re.findall(r"(\w+)\.class", handler.args) or [
                    re.sub(r"\W", "", method.params.split()[0]) if method.params else ""
                ]
                status = _status((method.has("ResponseStatus") or _Ann("", "", 0, 0)).value())
                answers = _entity_answers(method.body)
                if status is None:
                    status = answers[0]["status"] if answers else 200
                entry: dict[str, Any] = {"status": status}
                returned = re.search(r"\breturn\s+(.+?);", method.body, re.S)
                body = _java_value(returned.group(1)) if returned else _NOT
                if body is not _NOT:
                    entry["literal"] = body
                elif answers and "literal" in answers[0]:
                    entry["literal"] = answers[0]["literal"]
                for name in names:
                    self.handlers[name] = entry
                    if name in {
                        "MethodArgumentNotValidException",
                        "BindException",
                        "ConstraintViolationException",
                    }:
                        self.invalid_status = status
        for cls in self.classes.values():  # exceptions that carry their own status
            status_ann = cls.has("ResponseStatus")
            if status_ann and cls.name not in self.handlers:
                code = _status(status_ann.value() or status_ann.value("code"))
                if code:
                    self.handlers[cls.name] = {"status": code}

    def thrown(self, body: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in re.finditer(r"\bnew\s+(\w+)\s*\(|\b(\w+)::new\b", body):
            name = m.group(1) or m.group(2)
            if name == "ResponseStatusException":
                close = close_of(body, m.end() - 1)
                code = _status(split_top(body[m.end() : close])[0] if body[m.end() : close] else "")
                if code:
                    entry: dict[str, Any] = {"status": code}
                    if code == 404:
                        entry["when"] = "not_found"
                    out.append(entry)
                continue
            if name in self.handlers:
                entry = dict(self.handlers[name])
                if entry["status"] == 404:
                    entry["when"] = "not_found"
                out.append(entry)
            elif name in self.classes and re.search(r"Exception$", name):
                self.model.gap(name, f"{name} has no handler: Spring answers it with 500")
        return out

    # -- endpoints -------------------------------------------------------------------------

    def controllers(self) -> None:
        for cls in self.classes.values():
            rest = cls.has("RestController") is not None
            if not rest and cls.has("Controller") is None:
                continue
            body_default = rest or cls.has("ResponseBody") is not None
            base = cls.has("RequestMapping")
            prefixes = (base.strings() or base.strings("path")) if base else [""]
            class_roles, class_policies = self.method_security(cls.anns, cls.src.ref(cls.start))
            for method in cls.methods:
                verbs: list[tuple[str, list[str]]] = []
                for ann in method.anns:
                    if ann.name in MAPPINGS:
                        verbs.append(
                            (MAPPINGS[ann.name], ann.strings() or ann.strings("path") or [""])
                        )
                    elif ann.name == "RequestMapping":
                        # HEAD and OPTIONS come with every route; they are not endpoints.
                        names = [
                            n
                            for n in re.findall(r"RequestMethod\.(\w+)", ann.args)
                            if n in MAPPINGS.values()
                        ] or ["GET"]
                        paths = ann.strings() or ann.strings("path") or [""]
                        verbs += [(n, paths) for n in names]
                if not verbs:
                    if "public" in cls.src.text[method.start : method.start + 200].split("(")[0]:
                        self.unmapped.append(
                            f"{cls.src.ref(method.start)} {cls.name}.{method.name} (no mapping)"
                        )
                    continue
                if not body_default and method.has("ResponseBody") is None:
                    self.model.gap(
                        cls.src.ref(method.start),
                        f"{cls.name}.{method.name} renders "
                        "a server-side view (Thymeleaf pages are not read)",
                        0.6,
                    )
                for http_method, paths in verbs:
                    for prefix in prefixes:
                        for path in paths:
                            self.endpoint(
                                cls,
                                method,
                                http_method,
                                _join(prefix, path),
                                class_roles,
                                class_policies,
                            )

    def endpoint(
        self,
        cls: _Class,
        method: _Member,
        http: str,
        path: str,
        class_roles: list[str],
        class_policies: list[str],
    ) -> None:
        ref = cls.src.ref(method.start, method.end)
        name = cls.name.removesuffix("Controller") or cls.name
        rule = self.access(http, path)
        roles, policies = self.method_security(method.anns, ref)
        roles, policies = [*class_roles, *roles], [*class_policies, *policies]
        signed_in = bool(roles)
        if rule is not None:
            if rule.decision in {"authenticated", "role"}:
                signed_in = True
            if rule.decision == "role":
                roles = [*rule.roles, *roles]
                policies = [
                    self.policy(" ".join(rule.text.split()), rule.text, rule.roles, rule.ref),
                    *policies,
                ]
            elif rule.decision == "denyAll":
                self.model.gap(ref, f"{http} {path} is denied to everyone (denyAll)")
        elif self.rules:
            self.model.gap(ref, f"{http} {path} matches no security rule")
        endpoint: dict[str, Any] = {
            "id": self.model.new_id("EP", f"{name}-{method.name}"),
            "method": http,
            "path": path,
            "name": None,
            "handler": f"{cls.name}.{method.name}",
            "auth": {"scheme": self.auth_scheme if signed_in else None, "required": signed_in},
            "authorization": list(dict.fromkeys(policies)),
            "roles": list(dict.fromkeys(roles)),
            "responses": [],
            "side_effects": [],
            "provenance": provenance([ref], f"{EXTRACTOR}_controller", 0.9),
        }
        body_type, validated = None, False
        for part in split_top(method.params):
            if "@RequestBody" in part:
                validated = "@Valid" in part or "@Validated" in part
                m = re.search(r"([\w.]+(?:<[^>]*>)?)\s+\w+\s*$", part)
                body_type = m.group(1).rsplit(".", 1)[-1] if m else None
        responses = self.responses(method)
        if body_type and body_type in self.classes:
            endpoint["request"] = {
                "content_type": "application/json",
                "schema_ref": self.schema(self.classes[body_type]),
            }
            if validated:
                responses.append({"status": self.invalid_status, "when": "invalid"})
        elif body_type:
            self.model.gap(ref, f"the request body type {body_type} is not in the source")
        if signed_in:
            responses.append({"status": 401, "when": "anonymous"})
        if roles:
            responses.append({"status": 403, "when": "denied"})
        unique: dict[str, dict[str, Any]] = {}
        for entry in responses:
            unique.setdefault(json.dumps(entry, sort_keys=True), entry)
        endpoint["responses"] = list(unique.values())
        self.model.endpoints.append(endpoint)

    def responses(self, method: _Member) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        returns = method.type
        declared = method.has("ResponseStatus")
        status = _status(declared.value() or declared.value("code")) if declared else None
        if returns.startswith("ResponseEntity"):
            out += _entity_answers(method.body)
        else:
            entry: dict[str, Any] = {"status": status or 200}
            if returns == "void":
                entry["shape"] = "empty"
            elif _COLLECTION.match(returns):
                entry["shape"] = "list"
            elif returns.startswith("Page<"):
                entry["shape"] = "page"
                entry["per_page"] = 20
            else:
                returned = re.search(r"\breturn\s+(.+?);", method.body, re.S)
                value = _java_value(returned.group(1)) if returned else _NOT
                if value is not _NOT:
                    entry["literal"] = value
            out.append(entry)
        out += self.thrown(method.body)
        return out

    def schema(self, cls: _Class) -> str:
        if cls.name in self.schemas:
            return self.schemas[cls.name]
        members = (
            _record_components(cls, self.anns[cls.src.path])
            if cls.kind == "record"
            else (cls.fields)
        )
        properties: dict[str, Any] = {}
        required: list[str] = []
        for member in members:
            base = member.type.split("<", 1)[0]
            kind = _COLUMN_TYPES.get(base)
            prop: dict[str, Any] = dict(_JSON_TYPES.get(kind or "", {}))
            if _COLLECTION.match(member.type):
                prop = {"type": "array"}
            elif base in self.classes and self.classes[base].kind == "enum":
                prop = {"type": "string", "enum": _enum_values(self.classes[base])}
            elif not prop:
                prop = {"type": "object"}
            for ann in member.anns:
                if ann.name in {"NotNull", "NotBlank", "NotEmpty"}:
                    required.append(member.name)
                    if ann.name != "NotNull" and prop.get("type") == "string":
                        prop["minLength"] = max(1, int(prop.get("minLength") or 0))
                elif ann.name == "Size":
                    for key, target in (("min", "minLength"), ("max", "maxLength")):
                        value = ann.value(key)
                        if value and value.isdigit():
                            name = (
                                target
                                if prop.get("type") != "array"
                                else target.replace("Length", "Items")
                            )
                            prop[name] = int(value)
                elif ann.name in {"Min", "Max"}:
                    value = ann.value()
                    if value and re.fullmatch(r"-?\d+[lL]?", value):
                        prop["minimum" if ann.name == "Min" else "maximum"] = int(
                            value.rstrip("lL")
                        )
                elif ann.name in {"Positive", "PositiveOrZero"}:
                    prop["minimum"] = 1 if ann.name == "Positive" else 0
                elif ann.name in {"DecimalMin", "DecimalMax"}:
                    value = _lit(ann.value() or "")
                    if value and re.fullmatch(r"-?\d+(\.\d+)?", value):
                        prop["minimum" if ann.name == "DecimalMin" else "maximum"] = float(value)
                elif ann.name == "Email":
                    prop["format"] = "email"
                elif ann.name == "Pattern":
                    pattern = _lit(ann.value("regexp") or "")
                    if pattern:
                        prop["pattern"] = pattern
                elif ann.name in {"Valid", "JsonProperty", "JsonFormat", "Schema"}:
                    continue
                else:
                    prop.setdefault("x-rules", []).append(
                        f"@{ann.name}" + (f"({ann.args})" if ann.args else "")
                    )
            properties[member.name] = prop
        schema: dict[str, Any] = {"type": "object", "properties": properties}
        if required:
            schema["required"] = list(dict.fromkeys(required))
        schema_id = self.model.new_id("SCH", cls.name)
        self.schemas[cls.name] = schema_id
        self.model.schemas.append(
            {
                "id": schema_id,
                "name": cls.name,
                "json_schema": schema,
                "provenance": provenance([cls.ref()], f"{EXTRACTOR}_dto", 0.85),
            }
        )
        return schema_id

    # -- entities --------------------------------------------------------------------------

    def entities(self) -> None:
        entities = [c for c in self.classes.values() if c.has("Entity")]
        hashed = any(s.get("password_hash") for s in self.model.auth_schemes)
        tables: dict[str, str] = {}
        ids = {c.name: self.model.new_id("ENT", c.name) for c in entities}
        for cls in entities:
            table_ann = cls.has("Table")
            entity_ann = cls.has("Entity")
            entity_name = _lit(entity_ann.value("name") or "") if entity_ann else None
            table = (_lit(table_ann.value("name") or "") if table_ann else None) or snake(
                entity_name or cls.name
            )
            tables[cls.name] = table
        for cls in entities:
            fields: list[dict[str, Any]] = []
            relations: list[dict[str, Any]] = []
            for member in cls.fields:
                base = member.type.split("<", 1)[0]
                column_ann = member.has("Column")
                join = member.has("JoinColumn")
                if member.has("ManyToOne") or (member.has("OneToOne") and join):
                    target = ids.get(base)
                    column = (_lit(join.value("name") or "") if join else None) or (
                        f"{snake(member.name)}_id"
                    )
                    optional = (member.has("ManyToOne") or member.has("OneToOne")).value(  # type: ignore[union-attr]
                        "optional"
                    )
                    nullable = not (
                        (join and join.value("nullable") == "false") or optional == "false"
                    )
                    fields.append(
                        {
                            "name": column,
                            "type": "integer",
                            "nullable": nullable,
                            "references": {
                                "table": tables.get(base),
                                "column": "id",
                                **({"entity": target} if target else {}),
                            },
                        }
                    )
                    relations.append(
                        {
                            "name": member.name,
                            "kind": "many_to_one" if member.has("ManyToOne") else "one_to_one",
                            "target": target,
                            "fk": column,
                        }
                    )
                    continue
                if member.has("OneToMany") or member.has("ManyToMany") or member.has("OneToOne"):
                    inner = re.search(r"<(\w+)>", member.type)
                    target_name = inner.group(1) if inner else base
                    ann = (
                        member.has("OneToMany")
                        or member.has("ManyToMany")
                        or member.has("OneToOne")
                    )
                    mapped_by = _lit((ann.value("mappedBy") if ann else None) or "")
                    kind = (
                        "one_to_many"
                        if member.has("OneToMany")
                        else "many_to_many"
                        if member.has("ManyToMany")
                        else "one_to_one"
                    )
                    fk = None
                    if mapped_by and target_name in self.classes:
                        owner = next(
                            (m for m in self.classes[target_name].fields if m.name == mapped_by),
                            None,
                        )
                        owner_join = owner.has("JoinColumn") if owner else None
                        fk = (_lit(owner_join.value("name") or "") if owner_join else None) or (
                            f"{snake(mapped_by)}_id"
                        )
                    relations.append(
                        {
                            "name": member.name,
                            "kind": kind,
                            "target": ids.get(target_name),
                            "fk": fk,
                        }
                    )
                    continue
                if member.has("Embedded") or member.has("ElementCollection"):
                    self.model.gap(
                        cls.src.ref(member.start),
                        f"{cls.name}.{member.name} "
                        "(embedded or a collection of values) is not read",
                    )
                    continue
                column = (_lit(column_ann.value("name") or "") if column_ann else None) or snake(
                    member.name
                )
                f: dict[str, Any] = {"name": column}
                if column != member.name:
                    f["property"] = member.name
                column_type = _COLUMN_TYPES.get(base)
                target_enum = self.classes.get(base)
                if target_enum is not None and target_enum.kind == "enum":
                    enumerated = member.has("Enumerated")
                    if enumerated and "STRING" in enumerated.args:
                        f["type"], f["enum"] = "string", _enum_values(target_enum)
                    else:
                        f["type"], f["enum_ordinal"] = "integer", _enum_values(target_enum)
                elif column_type is None:
                    f["type"] = base
                else:
                    lob = column_type == "string" and member.has("Lob")
                    f["type"] = "text" if lob else column_type
                if base in {"OffsetDateTime", "ZonedDateTime"}:
                    f["timezone"] = "offset"
                not_null = (
                    base in _PRIMITIVES
                    or bool(member.has("Id"))
                    or (column_ann is not None and column_ann.value("nullable") == "false")
                    or any(member.has(n) for n in ("NotNull", "NotBlank", "NotEmpty"))
                )
                f["nullable"] = not not_null
                if member.has("Id"):
                    f["pk"] = True
                    if member.has("GeneratedValue") and f["type"] == "integer":
                        f["generated"] = "auto_increment"
                if f["type"] == "string":
                    length = column_ann.value("length") if column_ann else None
                    f["max_length"] = int(length) if length and length.isdigit() else 255
                if f["type"] == "decimal" and column_ann:
                    precision, scale = column_ann.value("precision"), column_ann.value("scale")
                    if precision and precision.isdigit():
                        f["precision"] = int(precision)
                    if scale and scale.isdigit():
                        f["scale"] = int(scale)
                if column_ann and column_ann.value("unique") == "true":
                    f["unique"] = True
                if hashed and column.lower() in _PASSWORD_COLUMNS:
                    f["semantic"] = "password_hash"
                fields.append(f)
            constraints: list[dict[str, Any]] = []
            indexes: list[dict[str, Any]] = []
            table_ann = cls.has("Table")
            if table_ann:
                for m in re.finditer(r"@UniqueConstraint\s*\(([^)]*)\)", table_ann.args):
                    columns = re.search(r"columnNames\s*=\s*(\{[^}]*\}|\"[^\"]*\")", m.group(1))
                    names = (
                        _Ann("", f"value = {columns.group(1)}", 0, 0).strings() if columns else []
                    )
                    constraints.append({"kind": "unique", "fields": names})
                for m in re.finditer(r"@Index\s*\(([^)]*)\)", table_ann.args):
                    columns = re.search(r"columnList\s*=\s*\"([^\"]*)\"", m.group(1))
                    if columns:
                        indexes.append({"fields": [c.strip() for c in columns.group(1).split(",")]})
            self.model.entities.append(
                {
                    "id": ids[cls.name],
                    "name": cls.name,
                    "table": tables[cls.name],
                    "fields": fields,
                    "relations": relations,
                    "constraints": constraints,
                    "indexes": indexes,
                    "queries": self.queries(cls.name),
                    "provenance": provenance([cls.ref()], f"{EXTRACTOR}_jpa", 0.9),
                }
            )
        self.migrations(set(tables.values()))

    def queries(self, entity: str) -> list[str]:
        """The query methods of the Spring Data repositories of ``entity``."""
        out: list[str] = []
        for cls in self.classes.values():
            if cls.kind != "interface" or not re.search(
                rf"(?:Jpa|Crud|PagingAndSorting|ListCrud)?Repository\s*<\s*{entity}\s*,", cls.header
            ):
                continue
            for method in cls.methods:
                query = method.has("Query")
                out.append(
                    f"{method.name}: {_lit(query.value() or '') or query.args}"
                    if query
                    else method.name
                )
        return out

    def migrations(self, tables: set[str]) -> None:
        resources = self.root / "src" / "main" / "resources"
        flyway = resources / "db" / "migration"
        if "flyway-core" in self.packages or flyway.is_dir():
            created: dict[str, str] = {}
            for path in sorted(flyway.glob("*.sql")) if flyway.is_dir() else []:
                rel = path.relative_to(self.root).as_posix()
                text = path.read_text(encoding="utf-8", errors="replace")
                for m in re.finditer(
                    r"create\s+table\s+(?:if\s+not\s+exists\s+)?[`\"]?(\w+)", text, re.I
                ):
                    created.setdefault(
                        m.group(1).lower(), f"{rel}:{text.count(chr(10), 0, m.start()) + 1}"
                    )
            for entity in self.model.entities:
                ref = created.get(str(entity["table"]).lower())
                if ref:
                    entity["provenance"]["source_refs"].append(ref)
            for table, ref in created.items():
                if table not in {t.lower() for t in tables}:
                    self.model.gap(
                        ref, f"table {table} is created by a migration but has no entity", 0.8
                    )
            self.framework_table("flyway_schema_history", "Flyway")
        if "liquibase-core" in self.packages:
            for table in ("databasechangelog", "databasechangeloglock"):
                self.framework_table(table, "Liquibase")

    def framework_table(self, table: str, owner: str) -> None:
        self.model.framework_tables.append(
            {
                "id": self.model.new_id("TBL", table),
                "name": table,
                "table": table,
                "fields": [],
                "provenance": provenance(
                    [f"(framework) {owner}"], f"{EXTRACTOR}_{owner.lower()}", 0.9
                ),
            }
        )

    # -- jobs ------------------------------------------------------------------------------

    def jobs(self) -> None:
        for cls in self.classes.values():
            for method in cls.methods:
                scheduled = method.has("Scheduled")
                listener = next(
                    (
                        a
                        for a in method.anns
                        if a.name
                        in {"KafkaListener", "RabbitListener", "JmsListener", "SqsListener"}
                    ),
                    None,
                )
                if scheduled is None and listener is None:
                    continue
                job: dict[str, Any] = {
                    "id": self.model.new_id("JOB", f"{cls.name}-{method.name}"),
                    "name": f"{cls.name}.{method.name}",
                    "trigger": "schedule" if scheduled else "queue",
                    "provenance": provenance(
                        [cls.src.ref(method.start, method.end)], f"{EXTRACTOR}_job", 0.9
                    ),
                }
                if scheduled is not None:
                    cron = _lit(scheduled.value("cron") or "")
                    if cron:
                        job["cron"] = self.resolve(cron)
                        job["cron_format"] = "spring"  # six fields, seconds first
                    for key in ("fixedRate", "fixedDelay"):
                        value = scheduled.value(key)
                        if value:
                            job["every_ms"] = int(value) if value.isdigit() else value
                else:
                    assert listener is not None
                    job["queue"] = ", ".join(
                        listener.strings("topics")
                        or listener.strings("queues")
                        or listener.strings("destination")
                    )
                self.model.jobs.append(job)

    def run(self) -> dict[str, Any]:
        self.load()
        self.read_config()
        self.security()
        self.advice()
        self.controllers()
        self.entities()
        self.jobs()
        if "spring-boot-starter-thymeleaf" in self.packages:
            self.model.gap("pom.xml", "Thymeleaf pages are not read yet", 0.6)
        if "spring-boot-starter-webflux" in self.packages:
            self.model.gap("pom.xml", "WebFlux functional routes are not read", 0.6)
        return self.model.to_dict(unmapped=self.unmapped)


def _enum_values(cls: _Class) -> list[str]:
    head = cls.body.split(";", 1)[0]
    return [
        m.group(1) for m in re.finditer(r"\b([A-Z][A-Z0-9_]*)\b\s*(?:\([^)]*\))?\s*(?:,|$)", head)
    ]


def _entity_answers(body: str) -> list[dict[str, Any]]:
    """What ``ResponseEntity`` calls in a method body answer."""
    out: list[dict[str, Any]] = []
    simple = {
        "ok": 200,
        "created": 201,
        "accepted": 202,
        "noContent": 204,
        "badRequest": 400,
        "notFound": 404,
        "unprocessableEntity": 422,
        "internalServerError": 500,
    }
    for m in re.finditer(r"ResponseEntity\s*\.\s*(?:<[^>]*>\s*)?(\w+)\s*\(", body):
        verb = m.group(1)
        close = close_of(body, m.end() - 1)
        args = body[m.end() : close]
        if verb == "status":
            status = _status(args)
        elif verb in simple:
            status = simple[verb]
        else:
            continue
        if status is None:
            continue
        entry: dict[str, Any] = {"status": status}
        chained = re.compile(r"\s*\.\s*body\s*\(").match(body, close + 1)
        value: Any = _NOT
        if chained:
            value = _java_value(body[chained.end() : close_of(body, chained.end() - 1)])
        elif verb == "ok" and args.strip():
            value = _java_value(args)
        if value is not _NOT:
            entry["literal"] = value
        if status == 204:
            entry["shape"] = "empty"
        if status == 404:
            entry["when"] = "not_found"
        out.append(entry)
    for m in re.finditer(r"new\s+ResponseEntity\s*<[^>]*>\s*\(", body):
        close = close_of(body, m.end() - 1)
        status = _status(body[m.end() : close])
        if status:
            out.append({"status": status})
    return out


def _join(*parts: str) -> str:
    segments = [s for p in parts for s in p.strip("/").split("/") if s]
    return "/" + "/".join(segments)


def extract(root: Path) -> dict[str, Any]:
    """The AppModel of the Spring Boot application at ``root``."""
    return _Extraction(root, detect(root) or {}).run()
