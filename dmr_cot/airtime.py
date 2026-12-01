# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""Airtime governor.

This is the part that keeps the bridge from keying a DMR slot into the ground.
A Tier II slot gives roughly 1-2 kbit/s gross; ATAK will happily emit far more
than that if nothing stands in the way. Every transmit decision goes through
AirtimeGovernor.

Four independent brakes, all of which must agree before a frame goes out:

  1. duty cycle     - rolling airtime budget over a window (default 10% / 60 s)
  2. pacing         - hard minimum gap between transmissions
  3. per-item rate  - a CoT UID resent too soon is dropped (ATAK re-sends
                      the same marker constantly while it is being dragged)
  4. listen-before-talk - the channel must not be busy

Nothing here is TAK-specific; it is a transmit shaper over an estimated
on-air duration.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Protocol

LOG = logging.getLogger(__name__)

# On-air cost, from the RadioFoundry user manual (docs/user/15-usb-network.md):
# the link carries packets of up to 586 bytes, and "a full-size packet keeps the
# channel for about 3 seconds (about 4 when it's sent confirmed)".
#
# So airtime is dominated by payload length, not by a fixed per-packet cost.
# Small packets are both quicker and more likely to survive a weak channel,
# since one lost burst loses the whole packet.
LINK_MTU = 586  # bytes the radio accepts on the link
UDP_PAYLOAD_MAX = 558  # usable UDP data in one transmission (556 over PPP)
FULL_PACKET_SECONDS = 3.0
FULL_PACKET_SECONDS_CONFIRMED = 4.0


class ChannelMonitor(Protocol):
    """Something that can say whether the channel is currently busy."""

    def busy(self) -> bool: ...


class NullMonitor:
    """No carrier sense available. Always claims the channel is clear."""

    def busy(self) -> bool:
        return False


@dataclass(frozen=True)
class AirtimePolicy:
    window_seconds: float = 60.0
    max_duty: float = 0.10
    min_gap_seconds: float = 1.5
    min_item_interval: float = 30.0
    pli_interval: float = 60.0
    lbt_timeout: float = 5.0

    def __post_init__(self) -> None:
        if not 0 < self.max_duty <= 1:
            raise ValueError("max_duty must be in (0, 1]")
        if self.window_seconds <= 0:
            raise ValueError("window_seconds must be positive")


@dataclass
class Decision:
    allowed: bool
    reason: str = "ok"

    def __bool__(self) -> bool:
        return self.allowed


@dataclass
class AirtimeGovernor:
    policy: AirtimePolicy = field(default_factory=AirtimePolicy)
    monitor: ChannelMonitor = field(default_factory=NullMonitor)
    clock: object = time.monotonic

    _sent: list[tuple[float, float]] = field(default_factory=list, init=False)
    _last_tx: float = field(default=float("-inf"), init=False)
    _last_item: dict[str, float] = field(default_factory=dict, init=False)

    def _now(self) -> float:
        return self.clock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.policy.window_seconds
        self._sent = [(t, d) for (t, d) in self._sent if t >= cutoff]

    def used_duty(self, now: float | None = None) -> float:
        now = self._now() if now is None else now
        self._prune(now)
        return sum(d for _, d in self._sent) / self.policy.window_seconds

    def check(self, size_bytes: int, uid: str | None = None, is_pli: bool = False) -> Decision:
        """Ask whether a frame may be transmitted. Does not consume budget."""
        now = self._now()
        cost = estimate_seconds(size_bytes)

        if uid is not None:
            interval = self.policy.pli_interval if is_pli else self.policy.min_item_interval
            last = self._last_item.get(uid)
            if last is not None and (now - last) < interval:
                return Decision(False, f"item {uid} resent {now - last:.1f}s < {interval:.0f}s")

        gap = now - self._last_tx
        if gap < self.policy.min_gap_seconds:
            return Decision(False, f"pacing: {gap:.2f}s since last tx")

        if (self.used_duty(now) + cost / self.policy.window_seconds) > self.policy.max_duty:
            return Decision(False, f"duty cycle: {self.used_duty(now) * 100:.1f}% used")

        if self.monitor.busy():
            return Decision(False, "channel busy (LBT)")

        return Decision(True)

    def commit(self, size_bytes: int, uid: str | None = None) -> None:
        """Record a transmission that actually happened."""
        now = self._now()
        self._sent.append((now, estimate_seconds(size_bytes)))
        self._last_tx = now
        if uid is not None:
            self._last_item[uid] = now

    def send_if_allowed(
        self, size_bytes: int, uid: str | None = None, is_pli: bool = False
    ) -> Decision:
        decision = self.check(size_bytes, uid=uid, is_pli=is_pli)
        if decision:
            self.commit(size_bytes, uid=uid)
        else:
            LOG.debug("suppressed %s byte frame: %s", size_bytes, decision.reason)
        return decision


def estimate_seconds(
    size_bytes: int,
    *,
    mtu: int = UDP_PAYLOAD_MAX,
    confirmed: bool = False,
) -> float:
    """Estimated on-air seconds for a payload, counting fragmentation.

    Cost scales with how much of a full packet is used, since the channel is
    held for the duration of the transmission. A 100-byte PLI is therefore
    cheap (~0.5 s) where a 558-byte frame is not (~3 s).
    """
    if size_bytes < 0:
        raise ValueError("size_bytes must be >= 0")
    full = FULL_PACKET_SECONDS_CONFIRMED if confirmed else FULL_PACKET_SECONDS
    whole, remainder = divmod(size_bytes, mtu)
    seconds = whole * full
    if remainder or size_bytes == 0:
        seconds += full * max(remainder, 1) / mtu
    return seconds
