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

import logging
from typing import Final

LOG = logging.getLogger(__name__)

PLI_TYPE_PREFIX: Final = "a-f-"
XML_PROLOG: Final = b"<?xml"


class CodecError(RuntimeError):
    pass


def _takproto():
    try:
        import takproto  # type: ignore
    except ImportError as exc:  # pragma: no cover - import guard
        raise CodecError(
            "takproto is required for on-air encoding: pip install takproto"
        ) from exc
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
    """TAK protobuf (Mesh) -> CoT XML. Passes XML through untouched."""
    if payload.lstrip().startswith(XML_PROLOG) or payload.lstrip().startswith(b"<event"):
        return payload
    tp = _takproto()
    try:
        return tp.parse_proto(payload).SerializeToString() if False else tp.proto2xml(payload)
    except AttributeError:
        # older/newer takproto surface: fall back to the parse + xml path
        parsed = tp.parse_proto(payload)
        if parsed is None:
            raise CodecError("takproto could not parse the frame")
        return bytes(str(parsed), "utf-8")
    except Exception as exc:  # noqa: BLE001
        raise CodecError(f"protobuf decode failed: {exc}") from exc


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
