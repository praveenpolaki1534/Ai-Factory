"""The application knowledge base of an imported project (17 §4, FR-EXT-05/06).

- :mod:`.discovery`: what the application is made of, for any stack, from the commit's file list
  and its manifests (languages, frameworks, package managers, build tools, databases, services).
- :mod:`.frontend`: its UI: libraries, components and their reuse, design tokens, breakpoints.
- :mod:`.modules`: its modules and how they depend on each other (the code index's parsers).
- :mod:`.documents`: the nine knowledge documents and the memory summaries, rendered from the
  above plus the AppModel and the analysis reports.
- :mod:`.service`: built once per commit by a worker job, kept in the object store, written into
  project memory and onto a run branch's ``.ai-factory/knowledge/``.

Everything here is deterministic: no model is called, nothing is executed, and the same commit
always gives the same documents.
"""
