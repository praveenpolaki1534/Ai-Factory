"""Project-management integrations (17 §6, E5): Jira Cloud, Azure DevOps, Linear, Trello and
GitHub Projects connected with the user's own token, items pulled as requirements, and status
updates and comments sent back for the feature runs that build them.

- :mod:`.providers`: the five clients behind one interface; :mod:`.http`: calls through the
  outbound rules; :mod:`.text`: provider text as plain text, acceptance criteria as a list.
- :mod:`.service`: the api side (validate, seal, bind, queue); :mod:`.jobs`: the worker side
  (unseal, call, store, record history).
"""
