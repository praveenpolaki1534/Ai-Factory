"""Deterministic LLM test doubles (11 §4): canonicalisation, replay/record, scripted, faults.

They implement the same :class:`~aifp.llm.provider.LLMProvider` contract as the real adapters, so
routing, budgets, caching and the ledger run unchanged against them.
"""
