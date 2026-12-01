"""Carrier sense via the radio's own status page.

RadioFoundry serves an HTTP status page and JSON on port 80 of the USB/PPP
link (NET_HTTP). That link is host-only - it never crosses RF - so polling it
costs no airtime, which makes it a usable listen-before-talk source.

UNVERIFIED: the exact JSON field naming has not been confirmed against the
firmware on our hardware. The monitor is written to accept several plausible
shapes and to fail open (channel reported clear) rather than wedge the bridge.
Confirm against the running radio and tighten _busy_from_json.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request

LOG = logging.getLogger(__name__)

BUSY_KEYS = ("rx", "receiving", "busy", "carrier", "squelch_open")


class RadioStatusMonitor:
    """Polls the radio's JSON status for receive state, with a short cache."""

    def __init__(
        self,
        base_url: str,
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
        self._warned = False

    @property
    def status_url(self) -> str:
        # Documented in the RadioFoundry user manual: "Programs can read
        # /status (JSON) and the debug link's sections at /api/view?section=core".
        return f"{self.base_url}/status"

    def _fetch(self) -> dict:
        req = urllib.request.Request(self.status_url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8", "replace"))

    @staticmethod
    def _busy_from_json(doc: dict) -> bool | None:
        for key in BUSY_KEYS:
            if key in doc:
                return bool(doc[key])
        radio = doc.get("radio")
        if isinstance(radio, dict):
            for key in BUSY_KEYS:
                if key in radio:
                    return bool(radio[key])
        state = doc.get("state") or doc.get("mode")
        if isinstance(state, str):
            return state.lower() in {"rx", "receiving", "busy"}
        return None

    def busy(self) -> bool:
        now = time.monotonic()
        if (now - self._cached_at) < self.cache_seconds:
            return self._cached
        try:
            doc = self._fetch()
        except (urllib.error.URLError, OSError, ValueError) as exc:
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

        busy = self._busy_from_json(doc)
        if busy is None:
            if not self._warned:
                LOG.warning(
                    "status JSON has no recognised receive field (keys: %s); LBT failing open",
                    ",".join(sorted(doc)[:8]),
                )
                self._warned = True
            busy = False
        self._cached = busy
        self._cached_at = now
        return busy
