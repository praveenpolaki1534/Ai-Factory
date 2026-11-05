"""Orchestration engine (08 Part A): runs, task graphs, scheduling, leases and recovery.

Pure decision code (``states``, ``globs``, ``fingerprint``, ``plan``, ``scheduler``) has no I/O,
so property tests exercise exactly what production runs. ``service`` and ``tick`` apply those
decisions to PostgreSQL in short transactions; ``jobs`` holds the worker handlers.
"""
