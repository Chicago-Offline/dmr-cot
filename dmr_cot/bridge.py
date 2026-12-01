# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""The bridge itself.

    ATAK (WiFi/LAN)  <--CoT XML/UDP-->  dmr-cot  <--protobuf/UDP-->  radio (PPP)

Two directions, one governor. Inbound from the air is never throttled; only
transmissions are, because only transmissions cost airtime.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import socket
import struct
import time
from dataclasses import dataclass

from .addressing import host_addr, talkgroup_addr
from .airtime import UDP_PAYLOAD_MAX, AirtimeGovernor
from .codec import cot_uid, is_pli, wire_to_xml, xml_to_wire

LOG = logging.getLogger(__name__)

ATAK_SA_GROUP = "239.2.3.1"
ATAK_SA_PORT = 6969
DMR_COT_PORT = 4242

# How long an injected frame stays recognisable as our own echo. ATAK SA
# multicast loops back to every socket on the host, including ours, so a frame
# we hand to ATAK arrives straight back at _from_lan. Without this it would be
# re-encoded and keyed again -- a feedback loop that bills real airtime.
ECHO_WINDOW_S = 30.0


@dataclass
class BridgeConfig:
    dmr_id: int
    talkgroup: int | None = None
    peers: tuple[int, ...] = ()
    local_group: str = ATAK_SA_GROUP
    local_port: int = ATAK_SA_PORT
    air_port: int = DMR_COT_PORT
    # Interface the ATAK SA group is joined on. ATAK lives on the LAN, so the
    # default route is right unless the operator says otherwise.
    iface_addr: str = "0.0.0.0"
    # Host side of the PPP/USB link to our own radio. Separate from iface_addr:
    # the air socket must sit on the radio link, never on WiFi.
    link_addr: str = "0.0.0.0"
    dry_run: bool = False

    def destinations(self) -> list[str]:
        dests = [str(talkgroup_addr(self.talkgroup))] if self.talkgroup else []
        dests += [str(host_addr(p)) for p in self.peers]
        if not dests:
            raise ValueError("configure a talkgroup or at least one peer DMR ID")
        return dests


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self, on_datagram) -> None:
        self._on_datagram = on_datagram
        self.transport: asyncio.DatagramTransport | None = None

    def connection_made(self, transport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr) -> None:
        self._on_datagram(data, addr)


class Bridge:
    def __init__(self, config: BridgeConfig, governor: AirtimeGovernor) -> None:
        self.config = config
        self.governor = governor
        self._lan: asyncio.DatagramTransport | None = None
        self._air: asyncio.DatagramTransport | None = None
        self.stats = {
            "lan_rx": 0,
            "air_tx": 0,
            "air_rx": 0,
            "lan_tx": 0,
            "suppressed": 0,
            "echoes": 0,
        }
        self._injected: dict[bytes, float] = {}

    async def start(self) -> None:
        loop = asyncio.get_running_loop()

        lan_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        lan_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        lan_sock.bind(("", self.config.local_port))
        mreq = struct.pack(
            "4s4s",
            socket.inet_aton(self.config.local_group),
            socket.inet_aton(self.config.iface_addr),
        )
        lan_sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
        self._lan, _ = await loop.create_datagram_endpoint(
            lambda: _Protocol(self._from_lan), sock=lan_sock
        )

        air_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        air_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        # Bind to this radio's own link address when we are talking to named
        # peers. Two bridges on one bench host would otherwise both sit on
        # ("", 4242) and the kernel hands each inbound frame to whichever
        # socket it likes, so half the traffic lands on the wrong radio.
        if self.config.peers and self.config.link_addr != "0.0.0.0":
            air_bind = self.config.link_addr
        else:
            air_bind = ""
        air_sock.bind((air_bind, self.config.air_port))
        if self.config.link_addr != "0.0.0.0" and self.config.talkgroup:
            # Talkgroup destinations are 225/8 multicast. Left to itself the
            # kernel sends those out the default route (WiFi), not the PPP link
            # to the radio, and nothing ever reaches the air.
            air_sock.setsockopt(
                socket.IPPROTO_IP,
                socket.IP_MULTICAST_IF,
                socket.inet_aton(self.config.link_addr),
            )
            LOG.info("multicast egress pinned to %s", self.config.link_addr)
        self._air, _ = await loop.create_datagram_endpoint(
            lambda: _Protocol(self._from_air), sock=air_sock
        )
        LOG.info(
            "bridge up: %s:%s <-> %s:%s",
            self.config.local_group,
            self.config.local_port,
            ",".join(self.config.destinations()),
            self.config.air_port,
        )

    def _from_lan(self, data: bytes, addr) -> None:
        """CoT out of ATAK. Shrink it, then ask the governor."""
        self.stats["lan_rx"] += 1
        if self._is_echo(data):
            self.stats["echoes"] += 1
            LOG.debug("ignoring our own injection (uid=%s)", cot_uid(data))
            return
        uid = cot_uid(data)
        wire = xml_to_wire(data)

        if len(wire) > UDP_PAYLOAD_MAX:
            LOG.warning("dropping %s byte frame (uid=%s): over one transmission", len(wire), uid)
            self.stats["suppressed"] += 1
            return

        decision = self.governor.send_if_allowed(len(wire), uid=uid, is_pli=is_pli(data))
        if not decision:
            self.stats["suppressed"] += 1
            LOG.debug("held uid=%s: %s", uid, decision.reason)
            return

        if self.config.dry_run or self._air is None:
            LOG.info("DRY RUN would send %s bytes (uid=%s)", len(wire), uid)
            return
        for dest in self.config.destinations():
            self._air.sendto(wire, (dest, self.config.air_port))
        self.stats["air_tx"] += 1

    def _from_air(self, data: bytes, addr) -> None:
        """Protobuf in off the air. Inflate and hand to ATAK. Never throttled."""
        self.stats["air_rx"] += 1
        try:
            xml = wire_to_xml(data)
        except Exception as exc:  # noqa: BLE001
            LOG.warning("undecodable %s byte frame from %s: %s", len(data), addr, exc)
            return
        if self._lan is not None:
            self._remember(xml)
            self._lan.sendto(xml, (self.config.local_group, self.config.local_port))
            self.stats["lan_tx"] += 1

    @staticmethod
    def _digest(payload: bytes) -> bytes:
        return hashlib.blake2b(payload, digest_size=16).digest()

    def _remember(self, payload: bytes) -> None:
        now = time.monotonic()
        self._injected[self._digest(payload)] = now
        if len(self._injected) > 256:
            cutoff = now - ECHO_WINDOW_S
            self._injected = {k: v for k, v in self._injected.items() if v > cutoff}

    def _is_echo(self, payload: bytes) -> bool:
        seen = self._injected.get(self._digest(payload))
        return seen is not None and (time.monotonic() - seen) < ECHO_WINDOW_S

    def close(self) -> None:
        for t in (self._lan, self._air):
            if t is not None:
                t.close()
