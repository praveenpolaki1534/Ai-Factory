"""Agent tools and the ToolGateway (04 §8, 00 §3.3).

Every tool call an agent makes goes through :class:`~aifp.tools.gateway.ToolGateway`:
authorisation, input validation, path policy, file leases, limits, execution, truncation and audit.
"""
