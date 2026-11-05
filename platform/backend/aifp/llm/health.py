"""Circuit breaker per (provider, model), in process memory (06 §7.2).

- **Closed → open** after 5 consecutive retryable failures, or when more than 50% of the calls in
  the last 2 minutes (at most the last 20, and at least 10 of them) failed retryably.
- **Open** for 60 s, doubling on each repeated trip up to 15 minutes. Then **half-open**: one
  probe call is let through. Success closes the circuit and resets the doubling; a retryable
  failure re-opens it for the doubled time.
- An ``AuthError`` opens the circuit for the whole **provider** (every model of it).
- Errors that are not the transport's fault (invalid request, refusal, missing model) count as
  "the provider answered" for health purposes.

The shared Postgres copy (``model_configurations.availability_status``) arrives with the registry
(06 §5); :meth:`CircuitBreaker.snapshot` is what it will persist.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from aifp.llm.types import AuthError, LLMError

BreakerState = Literal["closed", "open", "half_open"]
ANY_MODEL = "*"


@dataclass
class _Circuit:
    consecutive: int = 0
    calls: deque[tuple[float, bool]] = field(default_factory=deque)  # (time, retryable failure)
    opened_at: float | None = None
    open_s: float = 0.0
    trips: int = 0
    probing: bool = False


class CircuitBreaker:
    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        consecutive_failures: int = 5,
        window_calls: int = 20,
        window_s: float = 120.0,
        min_window_calls: int = 10,
        max_error_rate: float = 0.5,
        open_s: float = 60.0,
        max_open_s: float = 900.0,
    ) -> None:
        self._clock = clock
        self._consecutive = consecutive_failures
        self._window_calls = window_calls
        self._window_s = window_s
        self._min_window_calls = min_window_calls
        self._max_error_rate = max_error_rate
        self._open_s = open_s
        self._max_open_s = max_open_s
        self._circuits: dict[tuple[str, str], _Circuit] = {}

    def _circuit(self, provider: str, model: str) -> _Circuit:
        return self._circuits.setdefault((provider, model), _Circuit())

    def _state(self, circuit: _Circuit) -> BreakerState:
        if circuit.opened_at is None:
            return "closed"
        if self._clock() - circuit.opened_at < circuit.open_s:
            return "open"
        return "half_open"

    def _pair(self, provider: str, model: str) -> tuple[_Circuit, _Circuit]:
        return self._circuit(provider, ANY_MODEL), self._circuit(provider, model)

    def state(self, provider: str, model: str) -> BreakerState:
        """The worse of the provider-wide and the model circuit."""
        states = [self._state(circuit) for circuit in self._pair(provider, model)]
        if "open" in states:
            return "open"
        if "half_open" in states:
            return "half_open"
        return "closed"

    def allow(self, provider: str, model: str) -> bool:
        """May a call go to this model now? In half-open, exactly one probe is let through."""
        circuits = self._pair(provider, model)
        states = [self._state(circuit) for circuit in circuits]
        if "open" in states:
            return False
        half_open = [c for c, s in zip(circuits, states, strict=True) if s == "half_open"]
        if any(circuit.probing for circuit in half_open):
            return False
        for circuit in half_open:
            circuit.probing = True
        return True

    def record_success(self, provider: str, model: str) -> None:
        for circuit in self._pair(provider, model):
            if circuit.opened_at is not None and self._state(circuit) != "open":
                circuit.opened_at, circuit.trips, circuit.probing = None, 0, False
        circuit = self._circuit(provider, model)
        circuit.consecutive = 0
        self._remember(circuit, failed=False)

    def record_failure(self, provider: str, model: str, error: LLMError) -> None:
        if isinstance(error, AuthError):
            self._trip(self._circuit(provider, ANY_MODEL))
            return
        if not error.retryable:
            self.record_success(provider, model)  # the provider answered
            return
        circuit = self._circuit(provider, model)
        if self._state(circuit) == "half_open":
            self._trip(circuit)
            return
        circuit.consecutive += 1
        self._remember(circuit, failed=True)
        if circuit.consecutive >= self._consecutive or self._error_rate_exceeded(circuit):
            self._trip(circuit)

    def snapshot(self) -> dict[tuple[str, str], BreakerState]:
        return {key: self._state(circuit) for key, circuit in self._circuits.items()}

    # --- internals -------------------------------------------------------------------------------

    def _remember(self, circuit: _Circuit, *, failed: bool) -> None:
        now = self._clock()
        circuit.calls.append((now, failed))
        while circuit.calls and (
            len(circuit.calls) > self._window_calls or now - circuit.calls[0][0] > self._window_s
        ):
            circuit.calls.popleft()

    def _error_rate_exceeded(self, circuit: _Circuit) -> bool:
        if len(circuit.calls) < self._min_window_calls:
            return False
        failures = sum(failed for _, failed in circuit.calls)
        return failures / len(circuit.calls) > self._max_error_rate

    def _trip(self, circuit: _Circuit) -> None:
        circuit.trips += 1
        circuit.open_s = min(self._open_s * 2 ** (circuit.trips - 1), self._max_open_s)
        circuit.opened_at = self._clock()
        circuit.probing = False
        circuit.consecutive = 0
        circuit.calls.clear()
