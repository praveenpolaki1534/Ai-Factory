"""ASP.NET Core source into the AppModel (15 §5.2, static half; mapping catalogue 15 §7.3).

What is read, and from where:

- **Detection**: a ``*.csproj`` with ``Sdk="Microsoft.NET.Sdk.Web"`` (test projects skipped);
  the target framework, packages and whether nullable reference types are on.
- **Minimal APIs**: ``Map{Get,Post,Put,Patch,Delete}`` on the app or on ``MapGroup`` variables
  (nested groups compose), with ``RequireAuthorization([policy])`` / ``AllowAnonymous()`` on
  the route or its group, and the lambda's body type as the request schema.
- **Controllers** (``[ApiController]`` or ``ControllerBase``/``Controller``): class and action
  route templates with ``[controller]``/``[action]`` tokens, ``Http*`` attributes,
  ``[Authorize]``/``[AllowAnonymous]`` (with ``Roles``/``Policy``) and ``[FromBody]`` types.
- **EF Core**: ``DbContext``/``IdentityDbContext<TUser>`` classes, their ``DbSet<T>`` entities
  (table = the property's name), ``[Table]``, ``HasIndex(...).IsUnique()``, keys, data
  annotations (``Required``, ``MaxLength``, ``StringLength``, ``Column(TypeName)``,
  ``Precision``) and navigation properties.
- **Identity**: the user class (``IdentityUser`` columns and the v3 PBKDF2 password hash), the
  framework's tables, ``MapIdentityApi<T>()`` account endpoints.
- **Authorization policies** (``AddPolicy(name, p => p.RequireRole(...))``) and roles, request
  DTOs (classes and positional records with data annotations) and ``appsettings.json``.

The Roslyn extractor of 15 §5.2 (``aifp-dotnet-extract``, in the dotnet8 image) replaces this
where it runs; until then, conventions the text does not show (an ``IEntityTypeConfiguration``,
a custom route convention) are gaps.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aifp.analysis.appmodel import AppModel, provenance
from aifp.analysis.source import Source, close_of, files, literal, load, split_top

EXTRACTOR = "static_aspnet"
_VERBS = {"MapGet": "GET", "MapPost": "POST", "MapPut": "PUT", "MapPatch": "PATCH",
          "MapDelete": "DELETE"}  # fmt: skip
_HTTP_ATTRS = {"HttpGet": "GET", "HttpPost": "POST", "HttpPut": "PUT", "HttpPatch": "PATCH",
               "HttpDelete": "DELETE"}  # fmt: skip
_SERVICES = re.compile(
    r"^(I[A-Z]\w*|\w*DbContext|HttpContext|HttpRequest|ClaimsPrincipal|CancellationToken|"
    r"LinkGenerator|\w*Service|\w*Repository|UserManager<.*>|SignInManager<.*>)$"
)
_SCALARS = {
    "int": ("integer", None), "long": ("integer", None), "short": ("integer", None),
    "byte": ("integer", None), "uint": ("integer", None), "ulong": ("integer", None),
    "string": ("string", None), "char": ("string", None), "bool": ("boolean", None),
    "decimal": ("decimal", None), "double": ("float", None), "float": ("float", None),
    "DateTime": ("datetime", None), "DateTimeOffset": ("datetime", "offset"),
    "DateOnly": ("date", None), "TimeOnly": ("time", None), "TimeSpan": ("interval", None),
    "Guid": ("uuid", None), "byte[]": ("binary", None),
}  # fmt: skip
_JSON_TYPES = {"integer": "integer", "string": "string", "boolean": "boolean",
               "decimal": "number", "float": "number", "datetime": "string", "date": "string",
               "uuid": "string", "time": "string", "interval": "string"}  # fmt: skip
_COLLECTION = re.compile(r"^(?:ICollection|IList|List|IEnumerable|HashSet|ISet)<(\w+)>$")
# Columns ASP.NET Identity's IdentityUser maps to AspNetUsers.
IDENTITY_USER: list[tuple[str, str, dict[str, Any]]] = [
    ("Id", "string", {"pk": True, "max_length": 450}),
    ("UserName", "string", {"max_length": 256, "nullable": True}),
    ("NormalizedUserName", "string", {"max_length": 256, "nullable": True, "unique": True}),
    ("Email", "string", {"max_length": 256, "nullable": True}),
    ("NormalizedEmail", "string", {"max_length": 256, "nullable": True, "indexed": True}),
    ("EmailConfirmed", "boolean", {}),
    ("PasswordHash", "string", {"nullable": True, "semantic": "password_hash"}),
    ("SecurityStamp", "string", {"nullable": True}),
    ("ConcurrencyStamp", "string", {"nullable": True}),
    ("PhoneNumber", "string", {"nullable": True}),
    ("PhoneNumberConfirmed", "boolean", {}),
    ("TwoFactorEnabled", "boolean", {}),
    ("LockoutEnd", "datetime", {"nullable": True, "timezone": "offset"}),
    ("LockoutEnabled", "boolean", {}),
    ("AccessFailedCount", "integer", {}),
]
IDENTITY_TABLES = ["AspNetRoles", "AspNetUserRoles", "AspNetUserClaims", "AspNetUserLogins",
                   "AspNetUserTokens", "AspNetRoleClaims"]  # fmt: skip
# The account endpoints MapIdentityApi<TUser>() adds (ASP.NET Core 8).
IDENTITY_API = ["POST /register", "POST /login", "POST /refresh", "GET /confirmEmail",
                "POST /resendConfirmationEmail", "POST /forgotPassword", "POST /resetPassword",
                "POST /manage/2fa", "GET /manage/info", "POST /manage/info"]  # fmt: skip


@dataclass
class _Attr:
    name: str
    args: list[str]

    def arg(self, key: str | None = None) -> str | None:
        """The first positional argument, or the named one (``Roles = "Admin"``)."""
        for a in self.args:
            k, sep, v = a.partition("=")
            if key is None and not sep:
                return literal(a)
            if key is not None and sep and k.strip() == key:
                return literal(v.strip())
        return None


@dataclass
class _Class:
    name: str
    kind: str  # class | record
    bases: list[str]
    attrs: list[_Attr]
    body: str
    body_start: int
    params: str | None  # a positional record's parameter list
    src: Source
    start: int

    def has(self, attr: str) -> _Attr | None:
        return next((a for a in self.attrs if a.name == attr), None)


@dataclass
class _Member:
    name: str
    type: str
    attrs: list[_Attr]
    index: int  # in the class's source


@dataclass
class _Facts:
    classes: dict[str, _Class] = field(default_factory=dict)
    nullable: bool = False


# --- detection ---------------------------------------------------------------------------------


def detect(root: Path) -> dict[str, Any] | None:
    for path in sorted(root.rglob("*.csproj")):
        if any(p in {"bin", "obj"} for p in path.relative_to(root).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        if "Microsoft.NET.Test.Sdk" in text or "<IsTestProject>true" in text:
            continue
        if 'Sdk="Microsoft.NET.Sdk.Web"' not in text:
            continue
        framework = re.search(r"<TargetFramework>net(\d+)", text)
        return {
            "stack": "aspnetcore",
            "language": "csharp",
            "version": framework.group(1) if framework else None,
            "package_manager": "nuget",
            "evidence": [path.relative_to(root).as_posix()],
            "packages": sorted(re.findall(r'<PackageReference\s+Include="([^"]+)"', text)),
            "nullable": bool(re.search(r"<Nullable>enable</Nullable>", text)),
        }
    return None


# --- reading C# --------------------------------------------------------------------------------


def _attributes(text: str) -> list[_Attr]:
    """``[A, B(1)] [C(x = "y")]`` → attributes."""
    attrs: list[_Attr] = []
    i = 0
    while True:
        open_ = text.find("[", i)
        if open_ < 0:
            return attrs
        close = close_of(text, open_)
        for part in split_top(text[open_ + 1 : close]):
            part = re.sub(r"^\w+\s*:\s*", "", part)  # [property: Required]
            m = re.match(r"([\w.]+)\s*(?:\((.*)\))?\s*$", part, re.S)
            if m:
                name = m.group(1).rsplit(".", 1)[-1].removesuffix("Attribute")
                attrs.append(_Attr(name, split_top(m.group(2) or "")))
        i = close + 1


def _leading_attributes(text: str, index: int) -> tuple[list[_Attr], int]:
    """The attributes written just before ``text[index]`` (over modifiers and whitespace)."""
    j = index
    while True:
        k = j
        while k > 0 and text[k - 1].isspace():
            k -= 1
        m = re.search(r"(public|internal|private|protected|sealed|abstract|static|partial|"
                      r"virtual|override|async|readonly|required|new)$", text[:k])  # fmt: skip
        if m:
            j = m.start()
            continue
        if k > 0 and text[k - 1] == "]":
            depth, p = 0, k - 1
            while p >= 0:
                if text[p] == "]":
                    depth += 1
                elif text[p] == "[":
                    depth -= 1
                    if depth == 0:
                        break
                p -= 1
            j = max(p, 0)
            continue
        break
    return _attributes(text[j:index]), j


_DECL = re.compile(
    r"\b(class|record|struct)\s+(\w+)(?:<[^>{(]*>)?\s*(\()?",
)


def _classes(src: Source) -> list[_Class]:
    found: list[_Class] = []
    for m in _DECL.finditer(src.text):
        if m.group(1) == "struct":
            continue
        params = None
        after = m.end()
        if m.group(3):
            close = close_of(src.text, m.end() - 1)
            params = src.text[m.end() : close]
            after = close + 1
        brace = src.text.find("{", after)
        semi = src.text.find(";", after)
        header = src.text[after : brace if brace >= 0 else len(src.text)]
        bases = []
        if ":" in header.split("where", 1)[0] and (semi < 0 or brace < semi):
            bases = [b.strip() for b in split_top(header.split(":", 1)[1].split(" where ")[0])]
        elif semi >= 0 and (brace < 0 or semi < brace):
            head = src.text[after:semi]
            if ":" in head:
                bases = [b.strip() for b in split_top(head.split(":", 1)[1])]
        if brace >= 0 and (semi < 0 or brace < semi):
            body_end = close_of(src.text, brace)
            body, body_start = src.text[brace + 1 : body_end], brace + 1
        else:
            body, body_start = "", after
        attrs, start = _leading_attributes(src.text, m.start())
        found.append(_Class(m.group(2), m.group(1), bases, attrs, body, body_start, params, src,
                            start))  # fmt: skip
    return found


_PROPERTY = re.compile(
    r"public\s+(?:virtual\s+|required\s+|override\s+|new\s+)*"
    r"([\w.]+(?:<[\w<>,\s.?]+>)?(?:\[\])?\??)\s+(\w+)\s*(\{\s*get|=>)"
)


def _properties(cls: _Class) -> list[_Member]:
    members: list[_Member] = []
    for m in _PROPERTY.finditer(cls.body):
        # Only the class's own members: skip anything inside a nested block.
        if cls.body.count("{", 0, m.start()) != cls.body.count("}", 0, m.start()):
            continue
        attrs, _ = _leading_attributes(cls.body, m.start())
        members.append(_Member(m.group(2), m.group(1).strip(), attrs, cls.body_start + m.start()))
    return members


def _record_params(cls: _Class) -> list[_Member]:
    members: list[_Member] = []
    for part in split_top(cls.params or ""):
        attrs = _attributes(part[: part.rfind("]") + 1]) if part.lstrip().startswith("[") else []
        rest = part[part.rfind("]") + 1 :] if attrs else part
        m = re.match(r"\s*([\w.]+(?:<[\w<>,\s.?]+>)?(?:\[\])?\??)\s+(\w+)", rest)
        if m:
            members.append(_Member(m.group(2), m.group(1), attrs, cls.start))
    return members


def _type_info(type_: str, nullable_context: bool) -> tuple[str, bool]:
    """(base type without ``?``, nullable)."""
    nullable = type_.endswith("?")
    base = type_.rstrip("?")
    if base.startswith("Nullable<"):
        return base[9:-1], True
    if not nullable and not nullable_context and base in {"string", "byte[]"}:
        nullable = True  # without nullable reference types, a string may be null
    if not nullable and base not in _SCALARS:
        nullable = not nullable_context
    return base, nullable


# --- entities ----------------------------------------------------------------------------------


def _field(member: _Member, owner: str, nullable_context: bool) -> dict[str, Any] | None:
    base, nullable = _type_info(member.type, nullable_context)
    if base not in _SCALARS and not base.endswith("Enum"):
        return None
    kind, tz = _SCALARS.get(base, ("string", None))
    f: dict[str, Any] = {"name": member.name, "type": kind, "nullable": nullable}
    if tz:
        f["timezone"] = tz
    if member.name in {"Id", f"{owner}Id"} or any(a.name == "Key" for a in member.attrs):
        f["pk"] = True
        f["nullable"] = False
        if kind == "integer":
            f["generated"] = "auto_increment"
    for attr in member.attrs:
        if attr.name == "Required":
            f["nullable"] = False
        elif attr.name in {"MaxLength", "StringLength"} and attr.args and attr.args[0].isdigit():
            f["max_length"] = int(attr.args[0])
        elif attr.name == "Column":
            column_type = attr.arg("TypeName") or ""
            m = re.match(r"decimal\((\d+),\s*(\d+)\)", column_type)
            if m:
                f["precision"], f["scale"] = int(m.group(1)), int(m.group(2))
            name = attr.arg()
            if name:
                f["column"] = name
        elif attr.name == "Precision" and len(attr.args) == 2:
            f["precision"], f["scale"] = int(attr.args[0]), int(attr.args[1])
    return f


def _entities(facts: _Facts, model: AppModel) -> dict[str, str]:
    """Entities from every DbContext's DbSets (and the Identity user); IDs by class name."""
    contexts = [c for c in facts.classes.values()
                if any(re.match(r"(Identity)?DbContext\b", b) for b in c.bases)]  # fmt: skip
    tables: dict[str, tuple[str, _Class, str]] = {}  # class → (table, context, ref)
    identity_user: str | None = None
    for ctx in contexts:
        for m in re.finditer(r"DbSet<(\w+)>\s+(\w+)\s*(\{|=>)", ctx.body):
            tables[m.group(1)] = (m.group(2), ctx, ctx.src.ref(ctx.body_start + m.start()))
        for base in ctx.bases:
            identity = re.match(r"IdentityDbContext(?:<(\w+)[^>]*>)?", base)
            if identity:
                identity_user = identity.group(1) or "IdentityUser"
        for m in re.finditer(r"Entity<(\w+)>\(\)\s*\.ToTable\(\s*\"([^\"]+)\"", ctx.body):
            if m.group(1) in tables:
                tables[m.group(1)] = (m.group(2), *tables[m.group(1)][1:])
    if not contexts:
        model.gap("(project)", "no DbContext: the application stores no entities via EF Core",
                  0.7)  # fmt: skip
    ids: dict[str, str] = {}
    for name in [*tables, *([identity_user] if identity_user else [])]:
        ids[name] = model.new_id("ENT", name)
    for name, entity_id in ids.items():
        cls = facts.classes.get(name)
        is_identity = name == identity_user
        if cls is None and not is_identity:
            model.gap(tables[name][2], f"entity class {name} is not in the source")
            continue
        table_attr = cls.has("Table") if cls else None
        table = (table_attr.arg() if table_attr else None) or (
            "AspNetUsers" if is_identity else tables[name][0]
        )
        fields: list[dict[str, Any]] = []
        refs: list[str] = []
        if is_identity:
            fields = [{"name": n, "type": t, "nullable": False, **extra}
                      for n, t, extra in IDENTITY_USER]  # fmt: skip
            refs.append("(framework) Microsoft.AspNetCore.Identity.IdentityUser")
        relations: list[dict[str, Any]] = []
        if cls is not None:
            refs.append(cls.src.ref(cls.start, cls.body_start + len(cls.body)))
            props = _properties(cls)
            prop_names = {p.name for p in props}
            for prop in props:
                f = _field(prop, name, facts.nullable)
                if f is not None:
                    fields = [x for x in fields if x["name"] != f["name"]] + [f]
                    continue
                base, _ = _type_info(prop.type, facts.nullable)
                many = _COLLECTION.match(base)
                if many and many.group(1) in ids:
                    relations.append(
                        {
                            "name": prop.name,
                            "kind": "one_to_many",
                            "target": ids[many.group(1)],
                            "fk": f"{name}Id",
                        }
                    )
                elif base in ids:
                    fk = f"{prop.name}Id" if f"{prop.name}Id" in prop_names else None
                    relations.append(
                        {"name": prop.name, "kind": "many_to_one", "target": ids[base], "fk": fk}
                    )
        for relation in relations:  # the foreign key column points at the target
            holder = fields if relation["kind"] == "many_to_one" else None
            for f in holder or []:
                if f["name"] == relation["fk"]:
                    f["references"] = {"entity": relation["target"], "column": "Id"}
        constraints: list[dict[str, Any]] = []
        indexes: list[dict[str, Any]] = []
        for ctx in contexts:
            pattern = rf"Entity<{name}>\(\)\s*\.HasIndex\(\s*\w+\s*=>\s*(?:\w+\.(\w+)|new\s*\{{([^}}]*)\}})\)(\s*\.IsUnique\(\))?"  # noqa: E501
            for m in re.finditer(pattern, ctx.body):
                columns = [m.group(1)] if m.group(1) else re.findall(r"\.(\w+)", m.group(2))
                (constraints if m.group(3) else indexes).append(
                    {"kind": "unique", "fields": columns} if m.group(3) else {"fields": columns}
                )
                refs.append(ctx.src.ref(ctx.body_start + m.start()))
        model.entities.append(
            {
                "id": entity_id,
                "name": name,
                "table": table,
                "fields": fields,
                "relations": relations,
                "constraints": constraints,
                "indexes": indexes,
                "provenance": provenance(
                    [*([tables[name][2]] if name in tables else []), *refs],
                    f"{EXTRACTOR}_efcore",
                    0.85,
                ),
            }
        )
    if identity_user:
        for table in IDENTITY_TABLES:
            model.framework_tables.append(
                {"id": model.new_id("TBL", table), "name": table, "table": table, "fields": [],
                 "provenance": provenance(["(framework) ASP.NET Identity"], f"{EXTRACTOR}_identity",
                                          0.9)}
            )  # fmt: skip
    return ids


# --- request schemas ---------------------------------------------------------------------------


def _schema(cls: _Class, facts: _Facts, model: AppModel) -> str:
    existing = next((str(s["id"]) for s in model.schemas if s.get("name") == cls.name), None)
    if existing:
        return existing
    members = _record_params(cls) if cls.params else []
    members += _properties(cls)
    properties: dict[str, Any] = {}
    required: list[str] = []
    for member in members:
        base, nullable = _type_info(member.type, facts.nullable)
        kind = _SCALARS.get(base, ("object", None))[0]
        prop: dict[str, Any] = {"type": _JSON_TYPES.get(kind, "object")}
        if kind in {"datetime", "date"}:
            prop["format"] = "date-time" if kind == "datetime" else "date"
        elif kind == "uuid":
            prop["format"] = "uuid"
        for attr in member.attrs:
            if attr.name == "Required":
                required.append(member.name)
            elif attr.name in {"MaxLength", "StringLength"} and attr.args:
                prop["maxLength"] = int(attr.args[0]) if attr.args[0].isdigit() else attr.args[0]
                minimum = attr.arg("MinimumLength")
                if minimum is None:
                    m = re.search(r"MinimumLength\s*=\s*(\d+)", ",".join(attr.args))
                    if m:
                        prop["minLength"] = int(m.group(1))
            elif attr.name == "MinLength" and attr.args and attr.args[0].isdigit():
                prop["minLength"] = int(attr.args[0])
            elif attr.name == "Range" and len(attr.args) >= 2:
                for key, value in (("minimum", attr.args[0]), ("maximum", attr.args[1])):
                    number = value.strip()
                    if re.fullmatch(r"-?\d+(\.\d+)?", number):
                        prop[key] = float(number) if "." in number else int(number)
                    else:
                        prop[f"x-{key}"] = number  # int.MaxValue: kept as written
            elif attr.name == "EmailAddress":
                prop["format"] = "email"
            elif attr.name in {"Url"}:
                prop["format"] = "uri"
            elif attr.name == "RegularExpression" and attr.args:
                prop["pattern"] = literal(attr.args[0]) or attr.args[0]
            else:
                prop.setdefault("x-attributes", []).append(attr.name)
        if nullable:
            prop["type"] = [prop["type"], "null"]
        elif facts.nullable and base == "string" and member.name not in required:
            required.append(member.name)  # non-nullable reference type: model binding requires it
        properties[member.name] = prop
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(dict.fromkeys(required))
    schema_id = model.new_id("SCH", cls.name)
    model.schemas.append(
        {"id": schema_id, "name": cls.name, "json_schema": schema,
         "provenance": provenance([cls.src.ref(cls.start, cls.body_start + len(cls.body))],
                                  f"{EXTRACTOR}_dto", 0.85)}
    )  # fmt: skip
    return schema_id


def _body_type(params: str, facts: _Facts, method: str) -> _Class | None:
    """The request body of a handler: a ``[FromBody]`` parameter, or for a write the first
    parameter whose type is a class or record of the project that is not a service."""
    for part in split_top(params):
        attrs = _attributes(part[: part.rfind("]") + 1]) if part.lstrip().startswith("[") else []
        rest = part[part.rfind("]") + 1 :] if attrs else part
        m = re.match(r"\s*([\w.<>]+\??)\s+\w+", rest)
        if m is None:
            continue
        type_ = m.group(1).rstrip("?")
        if any(a.name in {"FromRoute", "FromQuery", "FromServices", "FromHeader"} for a in attrs):
            continue
        cls = facts.classes.get(type_)
        if cls is None or _SERVICES.match(type_):
            continue
        if any(a.name == "FromBody" for a in attrs) or method in {"POST", "PUT", "PATCH"}:
            return cls
    return None


# --- endpoints ---------------------------------------------------------------------------------


def _join(*parts: str) -> str:
    segments = [s for p in parts for s in p.strip("/").split("/") if s]
    return "/" + "/".join(segments)


def _chain_after(text: str, i: int) -> list[tuple[str, str]]:
    """``.A(x).B()`` after index ``i``: [(name, args)]."""
    calls: list[tuple[str, str]] = []
    while True:
        m = re.compile(r"\s*\.\s*(\w+)(?:<[^>]*>)?\s*\(").match(text, i)
        if m is None:
            return calls
        close = close_of(text, m.end() - 1)
        calls.append((m.group(1), text[m.end() : close]))
        i = close + 1


def _auth_from(calls: list[tuple[str, str]]) -> tuple[bool | None, list[str]]:
    required: bool | None = None
    policies: list[str] = []
    for name, args in calls:
        if name == "RequireAuthorization":
            required = True
            policies += [v for v in (literal(a) for a in split_top(args)) if v]
        elif name == "AllowAnonymous":
            required = False
    return required, policies


_RESULTS = re.compile(
    r"(?:\b(?:Results|TypedResults)\s*\.\s*|(?<![\w.]))(Ok|Created|CreatedAtAction|CreatedAtRoute|"
    r"Accepted|AcceptedAtAction|NoContent|BadRequest|Unauthorized|Forbid|NotFound|Conflict|"
    r"UnprocessableEntity|ValidationProblem|View|StatusCode)\s*(?:<[^>()]*>)?\s*\("
)
_RESULT_STATUS = {"Ok": 200, "Created": 201, "CreatedAtAction": 201, "CreatedAtRoute": 201,
                  "Accepted": 202, "AcceptedAtAction": 202, "NoContent": 204, "BadRequest": 400,
                  "ValidationProblem": 400, "Unauthorized": 401, "Forbid": 403, "NotFound": 404,
                  "Conflict": 409, "UnprocessableEntity": 422, "View": 200}  # fmt: skip
_LIST = re.compile(r"\.To(?:List|Array)(?:Async)?\s*\(\s*\)")
_LIST_TYPE = re.compile(r"\b(?:IEnumerable|IList|List|ICollection|IReadOnlyList)<|\[\]")


def _anonymous_literal(text: str) -> dict[str, Any] | None:
    """``new { status = "ok", count = 1 }`` as JSON (camelCase, as System.Text.Json writes it);
    None unless every member is a literal."""
    m = re.fullmatch(r"\s*new\s*\{(.*)\}\s*", text, re.S)
    if m is None:
        return None
    out: dict[str, Any] = {}
    for member in split_top(m.group(1)):
        name, sep, value = member.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not re.fullmatch(r"\w+", name):
            return None
        key = name[:1].lower() + name[1:]
        if (string := literal(value)) is not None:
            out[key] = string
        elif re.fullmatch(r"-?\d+", value):
            out[key] = int(value)
        elif value in {"true", "false"}:
            out[key] = value == "true"
        else:
            return None
    return out


def _member_body(text: str, i: int) -> str:
    """The body of a member whose parameter list closes at ``i``: a block or ``=> expr;``."""
    m = re.compile(r"\s*(\{|=>)").match(text, i + 1)
    if m is None:
        return ""
    if m.group(1) == "{":
        return text[m.end() - 1 : close_of(text, m.end() - 1) + 1]
    end = text.find(";", m.end())
    return text[m.end() : end if end != -1 else len(text)]


def _cs_responses(
    body: str, *, returns: str, signed_in: bool, validated: bool, constrained: bool
) -> list[dict[str, Any]]:
    """The answers a minimal API handler or a controller action gives (15 §6.1 ``responses``):
    the result helpers it returns (``Results.NotFound()``, ``CreatedAtAction(...)``), a list it
    returns (``ToListAsync()``, an ``IEnumerable<T>`` action) and a constant body
    (``Results.Ok(new { status = "ok" })``); then the framework's answers: 401 without sign-in,
    400 for invalid input in an ``[ApiController]``, 404 for a value a route constraint rejects."""
    out: list[dict[str, Any]] = []
    for m in _RESULTS.finditer(body):
        name = m.group(1)
        close = close_of(body, m.end() - 1)
        args = split_top(body[m.end() : close])
        if name == "StatusCode":
            if args and args[0].isdigit():
                out.append({"status": int(args[0])})
            continue
        entry: dict[str, Any] = {"status": _RESULT_STATUS[name]}
        if name == "NotFound":
            entry["when"] = "not_found"
        elif name == "View":
            entry["shape"] = "html"
        elif name == "NoContent":
            entry["shape"] = "empty"
        elif name == "Ok" and args and (value := _anonymous_literal(args[0])) is not None:
            entry["literal"] = value
        out.append(entry)
    if not any(200 <= e["status"] < 300 for e in out):
        if _LIST.search(body) or _LIST_TYPE.search(returns):
            out.append({"status": 200, "shape": "list"})
        elif "ActionResult<" in returns or (not out and body.strip()):
            out.append({"status": 200})
    if signed_in:
        out.append({"status": 401, "when": "anonymous"})
    if validated:
        out.append({"status": 400, "when": "invalid"})
    if constrained:
        out.append({"status": 404, "when": "constraint"})
    unique: dict[str, dict[str, Any]] = {}
    for entry in out:
        unique.setdefault(json.dumps(entry, sort_keys=True), entry)
    return list(unique.values())


def _minimal(src: Source, facts: _Facts, model: AppModel, policy_ids: dict[str, str]) -> None:
    groups: dict[str, tuple[str, bool | None, list[str]]] = {}
    for m in re.finditer(r"(?:var|[\w<>]+)\s+(\w+)\s*=\s*(\w+)\s*\.\s*MapGroup\s*\(", src.text):
        close = close_of(src.text, m.end() - 1)
        prefix = literal(split_top(src.text[m.end() : close])[0]) if m.end() < close else None
        if prefix is None:
            model.gap(src.ref(m.start()), "a route group whose prefix is not a literal")
            continue
        parent = groups.get(m.group(2), ("", None, []))
        required, policies = _auth_from(_chain_after(src.text, close + 1))
        groups[m.group(1)] = (_join(parent[0], prefix),
                              required if required is not None else parent[1],
                              [*parent[2], *policies])  # fmt: skip
    for m in re.finditer(r"\b(\w+)\s*\.\s*(Map(?:Get|Post|Put|Patch|Delete))\s*\(", src.text):
        close = close_of(src.text, m.end() - 1)
        args = split_top(src.text[m.end() : close])
        path = literal(args[0]) if args else None
        ref = src.ref(m.start(), close)
        if path is None:
            model.gap(ref, "a minimal API route whose pattern is not a literal")
            continue
        method = _VERBS[m.group(2)]
        prefix, group_required, group_policies = groups.get(m.group(1), ("", None, []))
        required, policies = _auth_from(_chain_after(src.text, close + 1))
        auth_required = required if required is not None else bool(group_required)
        handler_text = args[1] if len(args) > 1 else ""
        lambda_m = re.match(r"\s*(?:async\s+)?\(([^)]*)\)\s*=>", handler_text)
        handler = "lambda" if lambda_m else handler_text.strip() or None
        body = _body_type(lambda_m.group(1), facts, method) if lambda_m else None
        names = [*group_policies, *policies]
        full = _join(prefix, path)
        endpoint: dict[str, Any] = {
            "id": model.new_id("EP", f"{method}-{full}"),
            "method": method,
            "path": full,
            "name": None,
            "handler": handler,
            "auth": {
                "scheme": "AUTH-identity" if auth_required and model.auth_schemes else None,
                "required": auth_required,
            },
            "authorization": [policy_ids[n] for n in names if n in policy_ids],
            "responses": _cs_responses(
                handler_text[lambda_m.end() :] if lambda_m else "",
                returns="",
                signed_in=auth_required,
                validated=False,  # minimal APIs do not validate data annotations (.NET 8)
                constrained=bool(re.search(r"\{\w+:\w", full)),
            ),
            "side_effects": [],
            "provenance": provenance([ref], f"{EXTRACTOR}_minimal_api", 0.9),
        }
        for n in names:
            if n not in policy_ids:
                model.gap(ref, f"authorization policy '{n}' is not defined in the source")
        if body is not None:
            endpoint["request"] = {"content_type": "application/json",
                                   "schema_ref": _schema(body, facts, model)}  # fmt: skip
        model.endpoints.append(endpoint)


def _controllers(facts: _Facts, model: AppModel, policy_ids: dict[str, str]) -> list[str]:
    """Controller actions as endpoints; returns the public methods no route reaches."""
    unmapped: list[str] = []
    for cls in facts.classes.values():
        is_controller = cls.has("ApiController") or any(
            b in {"ControllerBase", "Controller"} for b in cls.bases
        )
        if not is_controller or cls.name == "Controller":
            continue
        name = cls.name.removesuffix("Controller")
        route = cls.has("Route")
        prefix = (route.arg() if route else "") or ""
        class_auth = cls.has("Authorize")
        class_anon = cls.has("AllowAnonymous")
        for m in re.finditer(r"public\s+(?:async\s+|virtual\s+|override\s+)*([\w<>,.\s?\[\]]+?)\s+"
                             r"(\w+)\s*\(", cls.body):  # fmt: skip
            if cls.body.count("{", 0, m.start()) != cls.body.count("}", 0, m.start()):
                continue
            if m.group(2) == cls.name:
                continue  # the constructor
            attrs, _ = _leading_attributes(cls.body, m.start())
            verbs = [(a, _HTTP_ATTRS[a.name]) for a in attrs if a.name in _HTTP_ATTRS]
            action_route = next((a for a in attrs if a.name == "Route"), None)
            if not verbs:
                if action_route is None and not any(a.name == "NonAction" for a in attrs):
                    unmapped.append(f"{cls.src.ref(cls.body_start + m.start())} "
                                    f"{cls.name}.{m.group(2)} (no Http* attribute)")  # fmt: skip
                continue
            close = close_of(cls.body, m.end() - 1)
            params = cls.body[m.end() : close]
            action_body = _member_body(cls.body, close)
            for attr, method in verbs:
                template = attr.arg() or (action_route.arg() if action_route else "") or ""
                full_template = template.lstrip("~") if template.startswith(("/", "~/")) else (
                    _join(prefix, template))  # fmt: skip
                path = _join(full_template.replace("[controller]", name).replace(
                    "[action]", m.group(2)))  # fmt: skip
                action_auth = next((a for a in attrs if a.name == "Authorize"), None)
                anonymous = any(a.name == "AllowAnonymous" for a in attrs) or (
                    class_anon is not None and action_auth is None)  # fmt: skip
                required = not anonymous and (action_auth is not None or class_auth is not None)
                names = [v for a in (class_auth, action_auth) if a
                         for v in (a.arg("Policy"), a.arg()) if v]  # fmt: skip
                roles = [r.strip() for a in (class_auth, action_auth) if a
                         for r in (a.arg("Roles") or "").split(",") if r.strip()]  # fmt: skip
                endpoint: dict[str, Any] = {
                    "id": model.new_id("EP", f"{name}-{m.group(2)}"),
                    "method": method,
                    "path": path,
                    "name": None,
                    "handler": f"{cls.name}.{m.group(2)}",
                    "auth": {"scheme": "AUTH-identity" if required and model.auth_schemes
                             else None, "required": required},
                    "authorization": [policy_ids[n] for n in names if n in policy_ids],
                    "roles": roles,
                    "responses": [],
                    "side_effects": [],
                    "provenance": provenance(
                        [cls.src.ref(cls.start), cls.src.ref(cls.body_start + m.start(),
                                                             cls.body_start + close)],
                        f"{EXTRACTOR}_controller",
                        0.9,
                    ),
                }  # fmt: skip
                body = _body_type(params, facts, method)
                if body is not None:
                    endpoint["request"] = {
                        "content_type": "application/json",
                        "schema_ref": _schema(body, facts, model),
                    }
                endpoint["responses"] = _cs_responses(
                    action_body,
                    returns=m.group(1),
                    signed_in=required,
                    validated=body is not None and cls.has("ApiController") is not None,
                    constrained=bool(re.search(r"\{\w+:\w", path)),
                )
                model.endpoints.append(endpoint)
    return unmapped


# --- the whole application ---------------------------------------------------------------------


def _is_test_path(rel: str) -> bool:
    return any(re.search(r"(^|\.)tests?$", p, re.I) for p in rel.split("/")[:-1])


def extract(root: Path) -> dict[str, Any]:
    """The AppModel of the ASP.NET Core application at ``root``."""
    detected = detect(root) or {}
    model = AppModel(stack=f"aspnetcore@{detected.get('version') or 'unknown'}")
    facts = _Facts(nullable=bool(detected.get("nullable")))
    sources: list[Source] = []
    for path in files(root, (".cs",)):
        rel = path.relative_to(root).as_posix()
        if _is_test_path(rel):
            continue
        src = load(root, path)
        if src is None:
            continue
        sources.append(src)
        for cls in _classes(src):
            facts.classes.setdefault(cls.name, cls)
    everything = "\n".join(s.text for s in sources)

    # Authentication and authorization.
    packages = " ".join(detected.get("packages") or [])
    if re.search(r"AddIdentity\w*<|IdentityDbContext|:\s*IdentityUser\b", everything) or (
        "Identity" in packages
    ):
        api = "MapIdentityApi<" in everything
        model.auth_schemes.append(
            {
                "id": "AUTH-identity",
                "kind": "token_and_cookie" if "AddIdentityApiEndpoints" in everything else "cookie",
                # ASP.NET Core Identity v3 hashes: PBKDF2, HMAC-SHA512, 100,000 iterations
                # (the .NET 7+ default), salted, base64 with a 0x01 format marker.
                "password_hash": {"algorithm": "pbkdf2", "format": "aspnet_identity_v3",
                                  "prf": "HMACSHA512", "iterations": 100000},
                "provided_endpoints": IDENTITY_API if api else [],
                "provenance": provenance(detected.get("evidence") or [], f"{EXTRACTOR}_identity",
                                         0.8),
            }
        )  # fmt: skip
        if api:
            # P6 slice 15: Identity's API signs in at POST /login with JSON and answers a bearer
            # token; the users a seeder creates through UserManager with a literal password.
            scheme = model.auth_schemes[-1]
            scheme["sign_in"] = {
                "endpoint_id": "AUTH-identity", "path": "/login", "page": None,
                "fields": {"identity": "email", "password": "password"}, "token": "accessToken",
            }  # fmt: skip
            users = _seed_users(sources)
            if users:
                scheme["seed_users"] = users
    if "AddJwtBearer" in everything:
        model.auth_schemes.append(
            {
                "id": "AUTH-jwt",
                "kind": "bearer_jwt",
                "provenance": provenance([], f"{EXTRACTOR}_auth", 0.8),
            }
        )
    policy_ids: dict[str, str] = {}
    for src in sources:
        for m in re.finditer(r"AddPolicy\(\s*\"([^\"]+)\"\s*,\s*(\w+)\s*=>", src.text):
            close = close_of(src.text, m.start() + len("AddPolicy"))
            rule = " ".join(src.text[m.end() : close].split())
            policy_id = model.new_id("POL", m.group(1))
            policy_ids[m.group(1)] = policy_id
            for role in re.findall(r"RequireRole\(([^)]*)\)", rule):
                for name in (literal(r) for r in split_top(role)):
                    if name and not any(r["name"] == name for r in model.roles):
                        model.roles.append({"id": model.new_id("ROLE", name), "name": name})
            roles = [
                name
                for role in re.findall(r"RequireRole\(([^)]*)\)", rule)
                for name in (literal(r) for r in split_top(role))
                if name
            ]
            model.policies.append(
                {"id": policy_id, "subject": None, "action": m.group(1), "rule": rule,
                 "rule_lang": "csharp", "roles": roles,
                 "provenance": provenance([src.ref(m.start(), close)], f"{EXTRACTOR}_policy", 0.85)}
            )  # fmt: skip

    _entities(facts, model)
    for src in sources:
        if re.search(r"\.\s*Map(?:Get|Post|Put|Patch|Delete|Group)\s*\(", src.text):
            _minimal(src, facts, model, policy_ids)
    unmapped = _controllers(facts, model, policy_ids)
    if "MapControllers()" not in everything and any(
        e.get("handler", "").count(".") == 1 and e["provenance"]["extractor"].endswith("controller")
        for e in model.endpoints
    ):
        model.gap("Program.cs", "controllers exist but MapControllers() was not found")
    for cls in facts.classes.values():
        if any(b in {"BackgroundService", "IHostedService"} for b in cls.bases):
            model.jobs.append(
                {
                    "id": model.new_id("JOB", cls.name),
                    "name": cls.name,
                    "trigger": "hosted_service",
                    "provenance": provenance(
                        [cls.src.ref(cls.start)], f"{EXTRACTOR}_hosted_service", 0.9
                    ),
                }
            )
    _config(root, model)
    return model.to_dict(unmapped=unmapped)


def _config(root: Path, model: AppModel) -> None:
    path = root / "appsettings.json"
    if not path.is_file():
        return
    try:
        text = path.read_text(encoding="utf-8-sig")
        data = json.loads(re.sub(r"^\s*//.*$", "", text, flags=re.M))
    except ValueError:
        model.gap("appsettings.json", "appsettings.json is not plain JSON")
        return

    def walk(prefix: str, value: Any) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(f"{prefix}:{k}" if prefix else k, v)
            return
        secret = bool(re.search(r"(password|secret|key|token|connectionstrings)", prefix, re.I))
        entry: dict[str, Any] = {"key": prefix, "secret": secret, "source_ref": "appsettings.json"}
        if not secret and value not in (None, ""):
            entry["default"] = value
        model.config.append(entry)

    walk("", data)


_NEW_USER = re.compile(r"\bvar\s+(\w+)\s*=\s*new\s+\w+\s*\{([^{}]*)\}")


def _seed_users(sources: list[Source]) -> list[dict[str, Any]]:
    """The users a seeder creates: ``var u = new AppUser { Email = "..." }`` then
    ``UserManager.CreateAsync(u, "<password>")`` with a literal password (P6 slice 15)."""
    users: list[dict[str, Any]] = []
    for src in sources:
        for made in _NEW_USER.finditer(src.text):
            name, body = made.group(1), made.group(2)
            email = re.search(r'\bEmail\s*=\s*"([^"]+)"', body) or re.search(
                r'\bUserName\s*=\s*"([^"]+)"', body
            )
            created = re.search(
                r"CreateAsync\(\s*" + re.escape(name) + r'\s*,\s*"([^"]*)"\s*\)', src.text
            )
            if email is not None and created is not None:
                users.append({"identity": email.group(1), "password": created.group(1),
                              "source_ref": src.ref(made.start())})  # fmt: skip
    return users
