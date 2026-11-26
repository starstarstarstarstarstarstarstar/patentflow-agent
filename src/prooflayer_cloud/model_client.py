"""The one way the service calls the model: the engine's client behind a circuit breaker.

Three protections, in the order a failing call meets them:

    timeout          one request may take so long and no longer      (the engine's client)
    retry            a failed request is sent again, waiting longer   (the engine's client)
                     each time, a few times
    circuit breaker  after several failed CALLS in a row, stop        (this file)
                     calling for a while

Why the third. When the model server is down, every job that needs it would otherwise spend
its full timeout and all its retries finding that out, one after the other: minutes each,
for an answer that is already known. A circuit breaker remembers. It works like the one in a
fuse box: after too many failures it "opens", and while it is open a call fails AT ONCE with
a message that says why and when the next try is. After the waiting time it lets ONE call
through as a trial; if that works it closes again, if not it stays open for another round.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from prooflayer.generate.client import LLMError

# The kinds of `LLMError` that say "the SERVER is in trouble". The others ("output": the
# reply was not the JSON asked for; "context": the prompt was too long) mean the server
# answered. Those are the request's problem and must not open the circuit.
SERVER_KINDS = frozenset({"transport", "timeout"})
CIRCUIT_OPEN = "circuit_open"


class CircuitBreaker:
    """Counts failed model calls in a row and refuses calls while the model is taken for down.

    One object is shared by everything in a process that calls the model. `clock` is replaced
    in tests so they can move time instead of waiting.
    """

    def __init__(
        self,
        failures: int = 3,
        reset_s: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if failures < 1:
            raise ValueError("failures must be at least 1")
        self.failures_allowed = failures
        self.reset_s = reset_s
        self._clock = clock
        # A lock is a "one at a time" token: the counters below are read and changed in
        # several steps, and two threads doing that together could lose a count.
        self._lock = threading.Lock()
        self._failures = 0
        self._opened_at: float | None = None
        self._trial_running = False
        self._last_error = ""

    @property
    def state(self) -> str:
        """`closed` (calls go through), `open` (calls are refused), `half_open` (the waiting
        time is over and the next call is the trial)."""
        with self._lock:
            if self._opened_at is None:
                return "closed"
            return "open" if self._clock() - self._opened_at < self.reset_s else "half_open"

    def _refusal(self, wait_s: float) -> LLMError:
        public = (
            f"The model was not called: the last {self._failures} calls to it failed, so it is "
            f"taken for down (circuit breaker open). Next try in {max(wait_s, 0):.0f} s."
        )
        refused = LLMError(
            f"{public} The last failure was: {self._last_error}", retryable=True, kind=CIRCUIT_OPEN
        )
        # `public` is the part fit for a user. The last failure names the model server's
        # address and may quote its reply: that belongs in the operator's log only.
        refused.public = public
        return refused

    def check(self) -> None:
        """Raise the refusal while the circuit is open. Changes nothing: for code that wants
        to know BEFORE it starts expensive work that ends in a model call."""
        with self._lock:
            if self._opened_at is not None:
                waited = self._clock() - self._opened_at
                if waited < self.reset_s:
                    raise self._refusal(self.reset_s - waited)

    def before_call(self) -> None:
        """Raise `LLMError(kind="circuit_open")` when the model must not be called now."""
        with self._lock:
            if self._opened_at is None:
                return
            waited = self._clock() - self._opened_at
            if waited < self.reset_s:
                raise self._refusal(self.reset_s - waited)
            if self._trial_running:
                # The trial call is on its way. Until it reports back, nobody else goes.
                raise self._refusal(0)
            self._trial_running = True

    def succeeded(self) -> None:
        with self._lock:
            self._failures, self._opened_at, self._trial_running = 0, None, False

    def abandoned(self) -> None:
        """A call ended in something that says nothing about the server (a bug on our side).
        Count nothing, but give the trial slot back: otherwise a trial call that dies this
        way would leave "a trial is on its way" set for the rest of the process's life."""
        with self._lock:
            self._trial_running = False

    def failed(self, error: Exception) -> None:
        with self._lock:
            was_trial, self._trial_running = self._trial_running, False
            self._failures += 1
            self._last_error = str(error)
            if was_trial or self._failures >= self.failures_allowed:
                self._opened_at = self._clock()  # open, or open again for a full round


class GuardedClient:
    """A model client with the breaker in front. Fits the engine's `ModelClient` shape.

    `server_failure` holds the last error that was the server's fault (or the breaker's
    refusal). The engine's generator turns a model error into an answer that abstains; the
    worker reads this field to tell "the model said it cannot answer" (a result, store it)
    from "the model could not be reached" (not a result, try the job again later).
    """

    def __init__(self, inner: Any, breaker: CircuitBreaker) -> None:
        self.inner = inner
        self.breaker = breaker
        self.model = inner.model
        self.server_failure: LLMError | None = None
        # The last model error of any kind, the server's fault or not.
        self.last_error: LLMError | None = None

    def complete(self, system: str, user: str, answer_model: Any, max_tokens: int = 1500) -> Any:
        try:
            self.breaker.before_call()
        except LLMError as refused:
            self.server_failure = self.last_error = refused
            raise
        try:
            reply = self.inner.complete(system, user, answer_model, max_tokens)
        except LLMError as error:
            self.last_error = error
            if error.kind in SERVER_KINDS:
                self.breaker.failed(error)
                self.server_failure = error
            else:
                self.breaker.succeeded()  # the server answered; the reply was the problem
            raise
        except BaseException:
            self.breaker.abandoned()
            raise
        self.breaker.succeeded()
        return reply

    def close(self) -> None:
        close = getattr(self.inner, "close", None)
        if close is not None:
            close()

    def __getattr__(self, name: str) -> Any:
        # Everything else (the call and token counters the generator reads) is the inner
        # client's. Python calls this only for a name it did not find on this object.
        return getattr(self.inner, name)
