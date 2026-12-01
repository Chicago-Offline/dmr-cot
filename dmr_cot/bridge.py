"""The bridge itself.

    ATAK (WiFi/LAN)  <--CoT XML/UDP-->  dmr-cot  <--protobuf/UDP-->  radio (PPP)

Two directions, one governor. Inbound from the air is never throttled; only
transmissions are, because only transmissions cost airtime.
"""

from __future__ import annotations

import asyncio
import logging
import socket
import struct
from dataclasses import dataclass

from .addressing import host_addr, talkgroup_addr
from .airtime import UDP_PAYLOAD_MAX, AirtimeGovernor
from .codec import cot_uid, is_pli, wire_to_xml, xml_to_wire

LOG = logging.getLogger(__name__)

ATAK_SA_GROUP = "239.2.3.1"
ATAK_SA_PORT = 6969
DMR_COT_PORT = 4242


@dataclass
class BridgeConfig:
    dmr_id: int
    talkgroup: int | None = None
    peers: tuple[int, ...] = ()
    local_group: str = ATAK_SA_GROUP
    local_port: int = ATAK_SA_PORT
    air_port: int = DMR_COT_PORT
    iface_addr: str = "0.0.0.0"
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
        self.stats = {"lan_rx": 0, "air_tx": 0, "air_rx": 0, "lan_tx": 0, "suppressed": 0}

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

        self._air, _ = await loop.create_datagram_endpoint(
            lambda: _Protocol(self._from_air), local_addr=("0.0.0.0", self.config.air_port)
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
            self._lan.sendto(xml, (self.config.local_group, self.config.local_port))
            self.stats["lan_tx"] += 1

    def close(self) -> None:
        for t in (self._lan, self._air):
            if t is not None:
                t.close()
