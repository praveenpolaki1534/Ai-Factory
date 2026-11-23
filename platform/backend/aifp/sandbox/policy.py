"""Command policy for the agent ``exec.*`` tools (09 SC-39, 08 §C7).

Commands are argv arrays executed without a shell, so shell metacharacters in an argument are
inert. The rules, ported from the CLI's ``safeArgv`` (``src/core/command-catalog.ts``):

- **Shape:** 1-64 arguments, each 1-1,000 characters, no control characters.
- **Executable:** ``argv[0]`` is a bare name (no path) on the stack adapter's allowlist. Shells,
  privilege tools, container and network clients, and ``git`` (history belongs to the platform)
  are always denied, whatever an adapter lists.
- **No inline code:** ``-c``, ``-e``, ``--eval``, ``--command``, ``--encodedcommand``, ``/c``.
  Scripts are files in the workspace, run by an allowlisted interpreter.
- **No URLs** (``://``) in any argument: they are how credentials and remote code get in.
- **No credential-like options:** an option (``-…``) or ``NAME=value`` assignment whose name looks
  like a credential (password, token, secret, key, auth, cookie, user…), and the short options
  ``-u``/``-p``/``-P``/``-H``. Unlike the CLI's catalog filter, plain positional arguments are not
  matched, so ``pytest tests/test_auth.py`` stays allowed: a path names a file, it carries no
  credential.
- **No installs:** dependencies change through the manifests a task writes (and names in
  ``task.report.deps_requested``) and platform install steps with an egress profile (08 §C8);
  agent commands run without network. What an attempt adds must come from the package registry
  (:mod:`aifp.adapters.manifests`): the report is handed back otherwise, and the platform's
  install of that manifest does not run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

MAX_ARGS = 64
MAX_ARG_CHARS = 1000
ALWAYS_DENIED = frozenset(
    {
        "sh", "bash", "zsh", "dash", "ksh", "fish", "cmd", "powershell", "pwsh", "env", "xargs",
        "sudo", "su", "doas", "chroot", "nsenter", "mount", "umount",
        "docker", "podman", "kubectl", "ssh", "scp", "curl", "wget", "nc", "ncat", "git",
    }
)  # fmt: skip
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_INLINE = re.compile(r"^(?:-[ce]|--(?:eval|command|encodedcommand)(?:=|$)|/c)", re.IGNORECASE)
_CREDENTIAL = re.compile(
    r"(?:pass(?:word|wd)?|pwd|token|secret|credential|key|auth(?:orization)?|bearer|basic|cookie"
    r"|user(?:name)?)(?:[^a-z0-9]|$)",
    re.IGNORECASE,
)
_SHORT_CREDENTIAL = re.compile(r"^-(?:u|p|P|H)(?:.|$)")
_ASSIGNMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_.-]*)=")
_INSTALL = {
    "pip": {"install", "uninstall", "download"},
    "pip3": {"install", "uninstall", "download"},
    "uv": {"add", "remove", "sync", "lock", "pip", "tool", "venv"},
    "npm": {"install", "i", "ci", "add", "uninstall", "update", "exec"},
    "pnpm": {"install", "i", "add", "remove", "update", "dlx"},
    "yarn": {"install", "add", "remove", "upgrade", "dlx"},
    "composer": {"install", "require", "remove", "update"},
}


class CommandDeniedError(ValueError):
    """The command breaks the policy; the message is safe to show to the agent."""


def _name(arg: str) -> str | None:
    """The option or variable name an argument carries (``--api-token=x`` → ``api-token``)."""
    if arg.startswith("-"):
        return arg.lstrip("-").split("=", 1)[0]
    match = _ASSIGNMENT.match(arg)
    return match.group(1) if match else None


def check(argv: list[str], allowed: Iterable[str]) -> None:
    if not argv or len(argv) > MAX_ARGS:
        msg = f"argv needs 1-{MAX_ARGS} arguments"
        raise CommandDeniedError(msg)
    for arg in argv:
        if not arg or len(arg) > MAX_ARG_CHARS or _CONTROL.search(arg):
            msg = f"arguments must be 1-{MAX_ARG_CHARS} printable characters"
            raise CommandDeniedError(msg)
    program = argv[0]
    if "/" in program or "\\" in program:
        msg = "argv[0] must be a bare command name, not a path"
        raise CommandDeniedError(msg)
    if program.lower() in ALWAYS_DENIED or program not in set(allowed):
        msg = f"{program} is not an allowed command here; allowed: {', '.join(sorted(allowed))}"
        raise CommandDeniedError(msg)
    for arg in argv[1:]:
        if _INLINE.match(arg):
            msg = f"inline code ({arg}) is not allowed; write a script file and run it"
            raise CommandDeniedError(msg)
        if "://" in arg:
            msg = "URLs are not allowed in commands"
            raise CommandDeniedError(msg)
        name = _name(arg)
        if _SHORT_CREDENTIAL.match(arg) or (name and _CREDENTIAL.search(name)):
            msg = f"credential-like argument {arg.split('=', 1)[0]!r} is not allowed"
            raise CommandDeniedError(msg)
    words = [a.lower() for a in argv if not a.startswith("-")]
    module = words[0] in {"python", "python3"} and "-m" in argv and len(words) > 1
    tool = words[1] if module else None  # python -m pip install ...
    for exe in filter(None, (words[0], tool)):
        rest = words[words.index(exe) + 1 :]
        if rest and rest[0] in _INSTALL.get(exe, set()):
            msg = "installs are not run by agents; request dependencies in task.report"
            raise CommandDeniedError(msg)
