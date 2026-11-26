"""The transformation dossier (18): what an imported application is, what it could become, and
what a person approved of it, before any migration is built.

A ``transform`` run writes a versioned dossier and no code. Every finding, recommendation and
requirement is an **item**: a row with a stable key, revisions, a status a person sets and the
evidence it rests on.

- :mod:`.model`: sections, item drafts, evidence classes and their rules. Pure.
- :mod:`.store`: dossiers and items in PostgreSQL: versions, revisions, decisions, staleness and
  the difference between two versions.
- :mod:`.facts`: what the platform already read from the code, with no model: the AppModel, the
  analysis reports and the knowledge base, as one pack every section reads.
- :mod:`.render`: a section, or the whole dossier, as Markdown.

The sections that need judgement are written by agents (:mod:`aifp.agents.transform`), one
structured answer each over the facts pack, never over the raw code.
"""
