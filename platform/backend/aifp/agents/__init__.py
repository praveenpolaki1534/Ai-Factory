"""Agents (04): definitions, playbooks, the agent runtime loop and the task executor.

``definitions`` loads and seeds ``platform/playbooks/agents.yaml``; ``playbooks`` renders the L1
role prompt from pinned skill sections and platform playbooks; ``runtime`` runs one attempt
(model calls through the LLM gateway, tools through the ToolGateway); ``executor`` is the
``task_execute`` job: worktree, attempt, commit, merge and the outcome for the orchestrator.
"""
