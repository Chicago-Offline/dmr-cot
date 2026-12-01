# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""Codec tests.

The decode half matters most: takproto 3.x ships xml2proto but no inverse,
so dmr_cot.codec reconstructs CoT XML itself. If that drifts, every frame
off the air is dropped as undecodable.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from dmr_cot.codec import (
    CodecError,
    cot_type,
    cot_uid,
    is_pli,
    wire_to_xml,
    xml_to_wire,
)

PLI = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<event version="2.0" uid="ANDROID-352413101234567" type="a-f-G-U-C"'
    b' how="m-g" time="2026-11-30T21:40:00.000Z" start="2026-11-30T21:40:00.000Z"'
    b' stale="2026-11-30T21:45:00.000Z">'
    b'<point lat="41.8781" lon="-87.6298" hae="181.0" ce="9.5" le="9999999.0"/>'
    b"<detail>"
    b'<takv os="29" version="4.10.0" device="GOOGLE PIXEL 7" platform="ATAK-CIV"/>'
    b'<contact endpoint="*:-1:stcp" callsign="KC9MHE"/>'
    b'<uid Droid="KC9MHE"/>'
    b'<precisionlocation altsrc="GPS" geopointsrc="GPS"/>'
    b'<__group role="Team Member" name="Cyan"/>'
    b'<status battery="88"/>'
    b'<track course="47.3" speed="1.2"/>'
    b"</detail></event>"
)

MARKER = (
    b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    b'<event version="2.0" uid="a1b2c3d4-0000-1111-2222-333344445555" type="a-h-G"'
    b' how="h-g-i-g-o" time="2026-11-30T21:40:00.000Z" start="2026-11-30T21:40:00.000Z"'
    b' stale="2026-11-30T22:40:00.000Z">'
    b'<point lat="41.9" lon="-87.7" hae="9999999.0" ce="9999999.0" le="9999999.0"/>'
    b'<detail><contact callsign="Target 1"/></detail></event>'
)


@pytest.mark.parametrize("sample", [PLI, MARKER], ids=["pli", "marker"])
def test_roundtrip_preserves_event_identity(sample: bytes) -> None:
    back = wire_to_xml(xml_to_wire(sample))
    before, after = ET.fromstring(sample), ET.fromstring(back)
    assert after.get("uid") == before.get("uid")
    assert after.get("type") == before.get("type")
    assert after.get("how") == before.get("how")


@pytest.mark.parametrize("sample", [PLI, MARKER], ids=["pli", "marker"])
def test_roundtrip_preserves_position(sample: bytes) -> None:
    back = wire_to_xml(xml_to_wire(sample))
    before = ET.fromstring(sample).find("point")
    after = ET.fromstring(back).find("point")
    assert after is not None and before is not None
    for attr in ("lat", "lon", "hae", "ce", "le"):
        assert float(after.get(attr)) == pytest.approx(float(before.get(attr)), abs=1e-6)


@pytest.mark.parametrize("sample", [PLI, MARKER], ids=["pli", "marker"])
def test_roundtrip_times_keep_atak_millisecond_format(sample: bytes) -> None:
    after = ET.fromstring(wire_to_xml(xml_to_wire(sample)))
    for attr in ("time", "start", "stale"):
        value = after.get(attr)
        assert value.endswith("Z")
        assert len(value.split(".")[-1]) == 4, f"{attr}={value} is not .mmmZ"


def test_roundtrip_is_well_formed_and_stable() -> None:
    once = wire_to_xml(xml_to_wire(PLI))
    twice = wire_to_xml(xml_to_wire(once))
    ET.fromstring(once)
    assert once == twice


def test_protobuf_is_substantially_smaller_than_xml() -> None:
    wire = xml_to_wire(PLI)
    assert not wire.lstrip().startswith(b"<")
    assert len(wire) < len(PLI) * 0.6


def test_detail_survives_the_round_trip() -> None:
    detail = ET.fromstring(wire_to_xml(xml_to_wire(PLI))).find("detail")
    assert detail is not None
    tags = {child.tag for child in detail}
    assert {"contact", "__group", "takv", "track", "status", "precisionlocation"} <= tags
    assert detail.find("contact").get("callsign") == "KC9MHE"
    assert detail.find("status").get("battery") == "88"


def test_unmodelled_detail_rides_as_raw_xml() -> None:
    # <uid Droid=...> has no protobuf field; takproto parks it in xmlDetail.
    detail = ET.fromstring(wire_to_xml(xml_to_wire(PLI))).find("detail")
    assert detail.find("uid").get("Droid") == "KC9MHE"


def test_xml_passes_through_untouched() -> None:
    assert wire_to_xml(PLI) == PLI
    assert wire_to_xml(b"  <event/>") == b"  <event/>"


def test_garbage_raises_codec_error() -> None:
    with pytest.raises(CodecError):
        wire_to_xml(b"\x00\x01\x02 not a tak frame")


def test_helpers_read_attributes_without_a_parser() -> None:
    assert cot_uid(PLI) == "ANDROID-352413101234567"
    assert cot_type(PLI) == "a-f-G-U-C"
    assert is_pli(PLI) is True
    assert is_pli(MARKER) is False
    assert cot_uid(b"<event/>") is None
