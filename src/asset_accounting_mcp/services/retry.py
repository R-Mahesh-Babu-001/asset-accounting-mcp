"""Retry with exponential backoff.

Hard rules (see ``call_with_retry``):
* only errors that declare ``retryable`` are retried; anything else surfaces immediately;
* the number of retries is bounded (``max_retries``);
* an operation that is **not idempotent is never retried**, whatever the error. This server has no write
  path today, but the guard lives here so a future write cannot silently inherit read-retry behaviour.
"""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from ..utils.errors import AppError

T = TypeVar("T")
logger = logging.getLogger("asset_accounting_mcp.db.retry")


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    max_retries: int
    base_delay_s: float
    max_delay_s: float

    def backoff(self, retry_index: int, rand: Callable[[], float] = random.random) -> float:
        """Delay before retry number ``retry_index`` (0-based): exponential, capped, with equal jitter.

        The result lies in ``[ceiling/2, ceiling]`` where ``ceiling = min(max_delay, base * 2**retry_index)``,
        so retries from many callers spread out but never collapse to zero delay.
        """
        ceiling = min(self.max_delay_s, self.base_delay_s * (2**retry_index))
        return ceiling / 2 + rand() * ceiling / 2


async def call_with_retry(
    operation: Callable[[], Awaitable[T]],
    *,
    policy: RetryPolicy,
    idempotent: bool,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    rand: Callable[[], float] = random.random,
) -> T:
    """Run ``operation``; retry transient ``AppError``s per ``policy`` if (and only if) ``idempotent``."""
    max_attempts = policy.max_retries + 1 if idempotent else 1
    attempt = 0
    while True:
        attempt += 1
        try:
            return await operation()
        except AppError as exc:
            if not exc.retryable or attempt >= max_attempts:
                raise
            delay = max(policy.backoff(attempt - 1, rand), exc.retry_after_s or 0.0)
            logger.warning(
                "transient database error (%s); retry %d of %d in %.2fs",
                exc.code,
                attempt,
                policy.max_retries,
                delay,
            )
            await sleep(delay)
