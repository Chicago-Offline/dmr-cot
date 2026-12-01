# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

import pytest

from dmr_cot.addressing import AddressError, host_addr, parse, radio_addr, talkgroup_addr


def test_manual_example():
    # From the RadioFoundry user manual: "ID 9991234 is 12.152.116.66"
    assert str(radio_addr(9991234)) == "12.152.116.66"
    assert str(host_addr(9991234)) == "13.152.116.66"


def test_kc9mhe():
    assert str(radio_addr(3207125)) == "12.48.239.213"
    assert str(host_addr(3207125)) == "13.48.239.213"


def test_talkgroup():
    assert str(talkgroup_addr(1)) == "225.0.0.1"
    assert str(talkgroup_addr(3100)) == "225.0.12.28"


def test_roundtrip():
    assert parse(radio_addr(3207125)) == ("radio", 3207125)
    assert parse(host_addr(9991234)) == ("host", 9991234)
    assert parse(talkgroup_addr(31337)) == ("talkgroup", 31337)


@pytest.mark.parametrize("bad", [0, -1, 1 << 24])
def test_rejects_out_of_range(bad):
    with pytest.raises(AddressError):
        radio_addr(bad)


def test_rejects_foreign_space():
    with pytest.raises(AddressError):
        parse("192.168.1.1")
