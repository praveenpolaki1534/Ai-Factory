"""Where commands run (08 Part C): the ``SandboxClient`` interface, its backends and the evidence
ledger (``sandbox_environments``, ``sandbox_execs``).

Backends (``AIFP_SANDBOX_BACKEND``): ``none`` (gates report ``not_run``), ``local`` (plain
subprocesses in the worktree; development and CI only, refused in production by the settings) and
``runner`` (the hardened container sandbox-runner, E3.7).
"""
