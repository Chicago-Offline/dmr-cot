# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""Radio state and carrier sense from the RadioFoundry status endpoint.

RadioFoundry serves JSON at ``GET /status`` on port 80 of the USB/PPP link
(NET_HTTP). That link is host-only -- it never crosses RF -- so polling it
costs no airtime, which makes it a usable listen-before-talk source and a
safe place to read channel/mode before keying.

VERIFIED 2026-11-30 against a DM-32UV running RadioFoundry 62db1bae over
PPP (host 13.56.114.239 / radio 12.56.114.239). Captured document::

    {"radio":"DM-32UV","version":"62db1bae","uptime_s":1350,"state":"idle",
     "vfo":false,"codeplug":0,"zone":1,"pos":0,"zone_name":"Chicago PD",
     "channel_number":122,"channel":"CPD Citywide 1","rx_hz":460125000,
     "tx_hz":460125000,"mode":"fm","bw":"12.5","power":"L","rssi_dbm":-123,
     "squelch":5,"battery_pct":61,"battery_mv":7503,"hotspot":false,
     "led_green":false,"led_red":false,"backlight":20,"draws":4130,
     "tcp_open":1}

The ``state`` field is an index into the firmware table in ``core/net/http.c``::

    static const char *states[] = { "idle", "rx", "tx", "tx_denied" };

with "?" emitted for an out-of-range index. Anything outside that set is
treated as unknown rather than guessed at.
"""

from __future__ import annotations

import http.client
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

LOG = logging.getLogger(__name__)

#: Firmware states that mean the channel is occupied right now.
BUSY_STATES = frozenset({"rx", "tx", "tx_denied"})

#: Firmware states that mean the radio is idle and the channel is clear.
CLEAR_STATES = frozenset({"idle"})

#: US amateur allocations this bridge is allowed to key on, in Hz.
AMATEUR_BANDS_HZ: tuple[tuple[int, int], ...] = (
    (144_000_000, 148_000_000),
    (222_000_000, 225_000_000),
    (420_000_000, 450_000_000),
)

DEFAULT_BASE_URL = "http://12.0.0.1"


def in_amateur_band(hz: int | None) -> bool:
    """True if *hz* falls inside an allocation we are licensed to key on."""
    if hz is None:
        return False
    return any(low <= hz <= high for low, high in AMATEUR_BANDS_HZ)


@dataclass(frozen=True)
class RadioStatus:
    """One decoded ``/status`` document."""

    raw: dict = field(default_factory=dict, repr=False)

    @property
    def radio(self) -> str | None:
        return self.raw.get("radio")

    @property
    def version(self) -> str | None:
        return self.raw.get("version")

    @property
    def state(self) -> str | None:
        value = self.raw.get("state")
        return value.lower() if isinstance(value, str) else None

    @property
    def mode(self) -> str | None:
        value = self.raw.get("mode")
        return value.lower() if isinstance(value, str) else None

    @property
    def channel(self) -> str | None:
        return self.raw.get("channel")

    @property
    def channel_number(self) -> int | None:
        value = self.raw.get("channel_number")
        return value if isinstance(value, int) else None

    @property
    def zone_name(self) -> str | None:
        return self.raw.get("zone_name")

    @property
    def rx_hz(self) -> int | None:
        value = self.raw.get("rx_hz")
        return value if isinstance(value, int) else None

    @property
    def tx_hz(self) -> int | None:
        value = self.raw.get("tx_hz")
        return value if isinstance(value, int) else None

    @property
    def rssi_dbm(self) -> int | None:
        value = self.raw.get("rssi_dbm")
        return value if isinstance(value, int) else None

    @property
    def busy(self) -> bool | None:
        """True if occupied, False if clear, None if the state is unknown."""
        state = self.state
        if state in BUSY_STATES:
            return True
        if state in CLEAR_STATES:
            return False
        return None

    def transmit_blockers(self) -> list[str]:
        """Reasons this bridge must not key the radio as currently tuned.

        An empty list means the radio is parked on a DMR channel inside an
        amateur allocation. Anything else is a hard stop: the bridge only
        carries data over DMR, and keying an FM public-safety or commercial
        channel is not something an automated process gets to decide.
        """
        blockers: list[str] = []
        mode = self.mode
        if mode is None:
            blockers.append("radio mode unknown")
        elif mode != "dmr":
            blockers.append(f"channel mode is {mode!r}, not dmr")

        tx_hz = self.tx_hz
        if tx_hz is None:
            blockers.append("tx frequency unknown")
        elif not in_amateur_band(tx_hz):
            blockers.append(f"tx {tx_hz / 1e6:.4f} MHz is outside the amateur bands")

        return blockers

    @property
    def transmit_ok(self) -> bool:
        return not self.transmit_blockers()

    def summary(self) -> str:
        unk = "?"
        parts = [
            f"{self.radio or unk} fw {self.version or unk}",
            f"state={self.state or unk}",
            f"zone={self.zone_name or unk}",
            f"ch={self.channel_number or unk}:{self.channel or unk}",
            f"mode={self.mode or unk}",
        ]
        if self.rx_hz is not None:
            parts.append(f"rx={self.rx_hz / 1e6:.4f}MHz")
        if self.tx_hz is not None:
            parts.append(f"tx={self.tx_hz / 1e6:.4f}MHz")
        if self.rssi_dbm is not None:
            parts.append(f"rssi={self.rssi_dbm}dBm")
        return " ".join(parts)


def fetch_status(
    base_url: str = DEFAULT_BASE_URL,
    *,
    timeout: float = 2.0,
) -> RadioStatus:
    """GET ``/status`` and decode it. Raises on transport or JSON failure."""
    url = base_url.rstrip("/") + "/status"
    # The radio answers in HTTP/1.0 with "Connection: close". urllib's opener
    # chain misreads that and surfaces the 200 as a spurious 502, so talk
    # http.client directly and read the status line ourselves. Verified on the
    # bench radio: curl and http.client get 200, urlopen gets 502 on the same
    # request.
    parts = urllib.parse.urlsplit(url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=timeout)
    try:
        conn.request(
            "GET",
            parts.path or "/status",
            headers={"Accept": "application/json", "Connection": "close"},
        )
        resp = conn.getresponse()
        if resp.status != 200:
            raise OSError(f"GET {url} returned HTTP {resp.status} {resp.reason}")
        raw = resp.read()
    finally:
        conn.close()
    doc = json.loads(raw.decode("utf-8", "replace"))
    if not isinstance(doc, dict):
        raise TypeError(f"expected a JSON object from {url}, got {type(doc).__name__}")
    return RadioStatus(raw=doc)


class RadioStatusMonitor:
    """Polls ``/status`` for channel occupancy, with a short cache.

    Fails open by default: if the radio cannot be reached, or reports a state
    this code does not recognise, the channel is reported clear so the bridge
    degrades to plain duty-cycle pacing instead of wedging.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        cache_seconds: float = 0.25,
        timeout: float = 0.5,
        fail_open: bool = True,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.cache_seconds = cache_seconds
        self.timeout = timeout
        self.fail_open = fail_open
        self._cached: bool = False
        self._cached_at: float = float("-inf")
        self._last: RadioStatus | None = None
        self._warned = False

    @property
    def status_url(self) -> str:
        return self.base_url + "/status"

    @property
    def last(self) -> RadioStatus | None:
        """Most recent successfully decoded status, if any."""
        return self._last

    def _fetch(self) -> RadioStatus:
        return fetch_status(self.base_url, timeout=self.timeout)

    def busy(self) -> bool:
        now = time.monotonic()
        if (now - self._cached_at) < self.cache_seconds:
            return self._cached
        try:
            status = self._fetch()
        except (urllib.error.URLError, OSError, ValueError, TypeError) as exc:
            if not self._warned:
                LOG.warning(
                    "status poll failed (%s); LBT %s",
                    exc,
                    "disabled, failing open" if self.fail_open else "treating channel as busy",
                )
                self._warned = True
            self._cached = not self.fail_open
            self._cached_at = now
            return self._cached

        self._last = status
        busy = status.busy
        if busy is None:
            if not self._warned:
                LOG.warning(
                    "unrecognised radio state %r; LBT %s",
                    status.raw.get("state"),
                    "failing open" if self.fail_open else "treating channel as busy",
                )
                self._warned = True
            busy = not self.fail_open
        self._cached = busy
        self._cached_at = now
        return busy
