"""Bounded admission for solver jobs (the cancellation/state contract lives in
``qorvexa.contracts.solver_execution``).

``SolverAdmission`` bounds concurrent solves and queued solves. It never blocks past the caller's
deadline, rejects instead of growing, and releases its slot on every exit path.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from qorvexa.contracts.solver_execution import (
    CancelToken,
    ExecutionState,
    state_of_result,
)

__all__ = ["CancelToken", "ExecutionState", "SolverAdmission", "state_of_result"]


class SolverAdmission:
    """Bounded admission: ``max_concurrent`` running solves plus ``max_queued`` waiting ones.

    ``acquire`` returns False (never raises, never blocks beyond ``timeout``) when the capacity is
    exhausted, when the wait would exceed the caller's deadline, or when the token is cancelled.
    """

    def __init__(self, max_concurrent: int, max_queued: int = 0) -> None:
        if max_concurrent < 1 or max_queued < 0:
            raise ValueError("max_concurrent must be >= 1 and max_queued >= 0")
        self.max_concurrent = max_concurrent
        self.max_queued = max_queued
        self._cond = threading.Condition()
        self._running = 0
        self._queued = 0
        self.peak_running = 0

    @property
    def running(self) -> int:
        with self._cond:
            return self._running

    @property
    def queued(self) -> int:
        with self._cond:
            return self._queued

    def acquire(self, timeout: float = 0.0, token: CancelToken | None = None) -> bool:
        end = time.monotonic() + max(0.0, timeout)
        with self._cond:
            if self._running < self.max_concurrent and self._queued == 0:
                return self._take()
            if self._queued >= self.max_queued or timeout <= 0.0:
                return False
            self._queued += 1
            try:
                while True:
                    if token is not None and token.is_cancelled:
                        return False
                    if self._running < self.max_concurrent:
                        return self._take()
                    left = end - time.monotonic()
                    if left <= 0.0:
                        return False
                    self._cond.wait(min(left, 0.05))
            finally:
                self._queued -= 1

    def _take(self) -> bool:
        self._running += 1
        self.peak_running = max(self.peak_running, self._running)
        return True

    def release(self) -> None:
        with self._cond:
            if self._running > 0:
                self._running -= 1
            self._cond.notify()

    @contextmanager
    def slot(self, timeout: float = 0.0, token: CancelToken | None = None) -> Iterator[bool]:
        got = self.acquire(timeout, token)
        try:
            yield got
        finally:
            if got:
                self.release()
