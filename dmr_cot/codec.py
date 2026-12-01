# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""CoT wire encoding.

ATAK on the LAN speaks CoT XML (~1 kB for a position report). A DMR Tier II
slot does not have 1 kB to spare, so everything that crosses the air is
TAK protobuf (takproto Mesh format), which gets a PLI into the low hundreds
of bytes.

This module is deliberately thin: it is an adapter over takproto so the rest
of the bridge never touches a wire format directly, and so the XML fallback
stays in one obvious place.
"""

from __future__ import annotations

import datetime as _dt
import logging
import math
from typing import Final

LOG = logging.getLogger(__name__)

PLI_TYPE_PREFIX: Final = "a-f-"
XML_PROLOG: Final = b"<?xml"
XML_DECL: Final = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
_TIME_FMT: Final = "%Y-%m-%dT%H:%M:%S.%f"


class CodecError(RuntimeError):
    pass


def _takproto():
    try:
        import takproto  # type: ignore
    except ImportError as exc:  # pragma: no cover - import guard
        raise CodecError("takproto is required for on-air encoding: pip install takproto") from exc
    return takproto


def xml_to_wire(xml: bytes) -> bytes:
    """CoT XML -> TAK protobuf (Mesh). Falls back to XML if conversion fails."""
    tp = _takproto()
    try:
        out = tp.xml2proto(xml)
    except Exception as exc:  # noqa: BLE001 - any codec failure must not drop traffic
        LOG.warning("protobuf encode failed, sending XML (%s bytes): %s", len(xml), exc)
        return xml
    if not out:
        LOG.warning("protobuf encode produced nothing, sending XML")
        return xml
    return out


def wire_to_xml(payload: bytes) -> bytes:
    """TAK protobuf (Mesh or Stream) -> CoT XML. Passes XML through untouched."""
    stripped = payload.lstrip()
    if stripped.startswith((XML_PROLOG, b"<event")):
        return payload
    tp = _takproto()
    try:
        msg = tp.parse_proto(bytearray(payload))
    except Exception as exc:  # malformed air frame
        raise CodecError(f"protobuf decode failed: {exc}") from exc
    if msg is None:
        raise CodecError("protobuf decode failed: not a recognised TAK frame")
    try:
        return _message_to_xml(msg)
    except Exception as exc:
        raise CodecError(f"protobuf decode failed: {exc}") from exc


def _esc(value: str) -> str:
    return (
        value.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _num(value: float) -> str:
    """Format a CoT number the way ATAK writes it: no exponent, no float noise."""
    if math.isnan(value) or math.isinf(value):
        return "9999999.0"
    if float(value).is_integer():
        return f"{value:.1f}"
    return f"{round(float(value), 7):f}".rstrip("0")


def _ts(millis: int) -> str:
    """Epoch millis -> CoT time. ATAK writes 3 fractional digits, not 6."""
    when = (
        _dt.datetime.now(_dt.UTC)
        if not millis
        else _dt.datetime.fromtimestamp(millis / 1000.0, _dt.UTC)
    )
    return when.strftime(_TIME_FMT)[:-3] + "Z"


def _attrs(**kwargs: object) -> str:
    out = []
    for key, value in kwargs.items():
        if value in (None, "", 0) and key != "battery":
            continue
        out.append(f'{key}="{_esc(str(value))}"')
    return " ".join(out)


def _detail_to_xml(detail) -> str:  # protobuf message
    parts: list[str] = []
    present = {f.name for f, _ in detail.ListFields()}

    if "contact" in present:
        c = detail.contact
        parts.append(f"<contact {_attrs(endpoint=c.endpoint, callsign=c.callsign)}/>")
    if "group" in present:
        g = detail.group
        parts.append(f"<__group {_attrs(role=g.role, name=g.name)}/>")
    if "precisionLocation" in present:
        p = detail.precisionLocation
        parts.append(
            f"<precisionlocation {_attrs(altsrc=p.altsrc, geopointsrc=p.geopointsrc)}/>"
        )
    if "status" in present:
        parts.append(f"<status battery=\"{detail.status.battery}\"/>")
    if "takv" in present:
        t = detail.takv
        parts.append(
            f"<takv {_attrs(os=t.os, version=t.version, device=t.device, platform=t.platform)}/>"
        )
    if "track" in present:
        tr = detail.track
        parts.append(f"<track {_attrs(course=_num(tr.course), speed=_num(tr.speed))}/>")
    if "xmlDetail" in present and detail.xmlDetail:
        # Everything takproto could not model natively rides as a raw XML blob.
        parts.append(detail.xmlDetail)

    return "".join(parts)


def _message_to_xml(msg) -> bytes:  # protobuf message
    """Rebuild CoT XML from a TakMessage.

    takproto 3.x ships xml2proto but no inverse, so the decode half of the
    bridge lives here. Field coverage matches takproto's own CotEvent/Detail
    schema; anything outside it already arrived in detail.xmlDetail.
    """
    e = msg.cotEvent
    head = (
        f'<event version="2.0" uid="{_esc(e.uid)}" type="{_esc(e.type)}"'
        f' how="{_esc(e.how)}" time="{_ts(e.sendTime)}"'
        f' start="{_ts(e.startTime)}" stale="{_ts(e.staleTime)}">'
    )
    point = (
        f'<point lat="{_num(e.lat)}" lon="{_num(e.lon)}" hae="{_num(e.hae)}"'
        f' ce="{_num(e.ce)}" le="{_num(e.le)}"/>'
    )
    detail = _detail_to_xml(e.detail) if e.HasField("detail") else ""
    detail_xml = f"<detail>{detail}</detail>" if detail else ""
    return (XML_DECL + head + point + detail_xml + "</event>").encode("utf-8")


def cot_uid(xml: bytes) -> str | None:
    """Pull the event UID out of a CoT XML frame, cheaply, without a parser."""
    marker = b'uid="'
    start = xml.find(marker)
    if start < 0:
        return None
    start += len(marker)
    end = xml.find(b'"', start)
    if end < 0:
        return None
    return xml[start:end].decode("utf-8", "replace")


def cot_type(xml: bytes) -> str | None:
    marker = b'type="'
    start = xml.find(marker)
    if start < 0:
        return None
    start += len(marker)
    end = xml.find(b'"', start)
    if end < 0:
        return None
    return xml[start:end].decode("utf-8", "replace")


def is_pli(xml: bytes) -> bool:
    """True for a self-position report of any self type (a-f-G-U-C and friends)."""
    t = cot_type(xml)
    return bool(t and t.startswith(PLI_TYPE_PREFIX))
