# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""RadioFoundry IP-over-DMR address mapping.

The firmware's DMR_IP_GATEWAY derives IPv4 addresses from 24-bit DMR IDs:

    12.<a>.<b>.<c>   the radio itself
    13.<a>.<b>.<c>   the host attached to that radio (PPP peer / USB-net peer)
    225.<a>.<b>.<c>  a talkgroup (225/8 is multicast space, which is the point)

where a.b.c are the three bytes of the ID, most significant first.

Example: DMR ID 3207125 (0x30EA95) -> 12.48.234.149 / 13.48.234.149
"""

from __future__ import annotations

import ipaddress

DMR_ID_MAX = 0xFFFFFF

RADIO_PREFIX = 12
HOST_PREFIX = 13
TALKGROUP_PREFIX = 225


class AddressError(ValueError):
    """Raised for IDs that cannot be expressed in the gateway's scheme."""


def _octets(value: int, what: str) -> tuple[int, int, int]:
    if not isinstance(value, int) or isinstance(value, bool):
        raise AddressError(f"{what} must be an int, got {type(value).__name__}")
    if value < 1 or value > DMR_ID_MAX:
        raise AddressError(f"{what} {value} outside 1..{DMR_ID_MAX} (24-bit)")
    return (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF


def _addr(prefix: int, value: int, what: str) -> ipaddress.IPv4Address:
    a, b, c = _octets(value, what)
    return ipaddress.IPv4Address(f"{prefix}.{a}.{b}.{c}")


def radio_addr(dmr_id: int) -> ipaddress.IPv4Address:
    """Address of the radio with this DMR ID."""
    return _addr(RADIO_PREFIX, dmr_id, "DMR ID")


def host_addr(dmr_id: int) -> ipaddress.IPv4Address:
    """Address of the host (EUD/Pi) attached to the radio with this DMR ID."""
    return _addr(HOST_PREFIX, dmr_id, "DMR ID")


def talkgroup_addr(talkgroup: int) -> ipaddress.IPv4Address:
    """Address of a talkgroup. Sending here is a group call."""
    return _addr(TALKGROUP_PREFIX, talkgroup, "talkgroup")


def parse(addr: str | ipaddress.IPv4Address) -> tuple[str, int]:
    """Inverse mapping. Returns (kind, id) where kind is radio|host|talkgroup."""
    ip = ipaddress.IPv4Address(addr)
    a, b, c, d = ip.packed
    kinds = {RADIO_PREFIX: "radio", HOST_PREFIX: "host", TALKGROUP_PREFIX: "talkgroup"}
    if a not in kinds:
        raise AddressError(f"{ip} is not in the RadioFoundry gateway space")
    return kinds[a], (b << 16) | (c << 8) | d
