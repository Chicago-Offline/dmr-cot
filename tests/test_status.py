# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""Tests against a verbatim /status capture from the bench DM-32UV.

Captured 2026-11-30 over PPP from RadioFoundry build 62db1bae.
"""

from __future__ import annotations

import copy

import pytest

from dmr_cot.status import (
    BUSY_STATES,
    CLEAR_STATES,
    RadioStatus,
    RadioStatusMonitor,
    in_amateur_band,
)

# Verbatim, as returned by GET /status on the bench radio.
CAPTURE = {
    "radio": "DM-32UV",
    "version": "62db1bae",
    "uptime_s": 1350,
    "state": "idle",
    "vfo": False,
    "codeplug": 0,
    "zone": 1,
    "pos": 0,
    "zone_name": "Chicago PD",
    "channel_number": 122,
    "channel": "CPD Citywide 1",
    "rx_hz": 460125000,
    "tx_hz": 460125000,
    "mode": "fm",
    "bw": "12.5",
    "power": "L",
    "rssi_dbm": -123,
    "squelch": 5,
    "battery_pct": 61,
    "battery_mv": 7503,
    "hotspot": False,
    "led_green": False,
    "led_red": False,
    "backlight": 20,
    "draws": 4130,
    "tcp_open": 1,
}


def capture(**overrides) -> RadioStatus:
    doc = copy.deepcopy(CAPTURE)
    doc.update(overrides)
    return RadioStatus(raw=doc)


def test_fields_decode_from_the_real_capture():
    st = capture()
    assert st.radio == "DM-32UV"
    assert st.version == "62db1bae"
    assert st.state == "idle"
    assert st.mode == "fm"
    assert st.zone_name == "Chicago PD"
    assert st.channel_number == 122
    assert st.channel == "CPD Citywide 1"
    assert st.rx_hz == 460_125_000
    assert st.tx_hz == 460_125_000
    assert st.rssi_dbm == -123


def test_state_table_matches_the_firmware():
    # core/net/http.c: static const char *states[] = {"idle","rx","tx","tx_denied"};
    assert CLEAR_STATES == {"idle"}
    assert BUSY_STATES == {"rx", "tx", "tx_denied"}
    assert CLEAR_STATES.isdisjoint(BUSY_STATES)


@pytest.mark.parametrize("state", sorted(BUSY_STATES))
def test_busy_states_report_occupied(state):
    assert capture(state=state).busy is True


def test_idle_reports_clear():
    assert capture(state="idle").busy is False


@pytest.mark.parametrize("state", ["?", "", "weird", None, 3])
def test_unknown_state_is_none_not_a_guess(state):
    assert capture(state=state).busy is None


def test_as_found_channel_has_exactly_two_blockers():
    # The radio arrived parked on an FM public-safety channel well outside
    # any amateur allocation. Both facts must be caught.
    blockers = capture().transmit_blockers()
    assert len(blockers) == 2
    assert any("not dmr" in b for b in blockers)
    assert any("outside the amateur bands" in b for b in blockers)
    assert capture().transmit_ok is False


@pytest.mark.parametrize("tx_hz", [441_000_000, 145_790_000, 223_500_000])
def test_dmr_inside_amateur_bands_is_allowed(tx_hz):
    st = capture(mode="dmr", rx_hz=tx_hz, tx_hz=tx_hz)
    assert st.transmit_blockers() == []
    assert st.transmit_ok is True


def test_gmrs_dmr_is_still_refused():
    # 462.5625 MHz is GMRS ch 1. Digital voice/data is not permitted there,
    # and it is outside our allocation regardless.
    st = capture(mode="dmr", rx_hz=462_562_500, tx_hz=462_562_500)
    blockers = st.transmit_blockers()
    assert len(blockers) == 1
    assert "outside the amateur bands" in blockers[0]


def test_fm_inside_the_band_is_refused_for_being_fm():
    st = capture(mode="fm", rx_hz=146_520_000, tx_hz=146_520_000)
    blockers = st.transmit_blockers()
    assert len(blockers) == 1
    assert "not dmr" in blockers[0]


def test_missing_fields_block_rather_than_pass():
    st = RadioStatus(raw={})
    blockers = st.transmit_blockers()
    assert len(blockers) == 2
    assert "radio mode unknown" in blockers
    assert "tx frequency unknown" in blockers


@pytest.mark.parametrize(
    "hz,expected",
    [
        (143_999_999, False),
        (144_000_000, True),
        (148_000_000, True),
        (148_000_001, False),
        (420_000_000, True),
        (450_000_000, True),
        (450_000_001, False),
        (460_125_000, False),
        (None, False),
    ],
)
def test_amateur_band_edges(hz, expected):
    assert in_amateur_band(hz) is expected


def test_summary_is_one_line_and_names_the_channel():
    text = capture().summary()
    assert "\n" not in text
    assert "DM-32UV" in text
    assert "CPD Citywide 1" in text
    assert "460.1250MHz" in text


def test_monitor_fails_open_when_the_radio_is_unreachable(monkeypatch):
    mon = RadioStatusMonitor("http://12.0.0.1", cache_seconds=0.0)

    def boom():
        raise OSError("no route to host")

    monkeypatch.setattr(mon, "_fetch", boom)
    assert mon.busy() is False
    assert mon.last is None


def test_monitor_can_fail_closed(monkeypatch):
    mon = RadioStatusMonitor("http://12.0.0.1", cache_seconds=0.0, fail_open=False)

    def boom():
        raise OSError("no route to host")

    monkeypatch.setattr(mon, "_fetch", boom)
    assert mon.busy() is True


def test_monitor_records_last_status(monkeypatch):
    mon = RadioStatusMonitor("http://12.0.0.1", cache_seconds=0.0)
    monkeypatch.setattr(mon, "_fetch", lambda: capture(state="rx"))
    assert mon.busy() is True
    assert mon.last is not None
    assert mon.last.channel == "CPD Citywide 1"


def test_monitor_caches_within_the_window(monkeypatch):
    calls = []

    def fetch():
        calls.append(1)
        return capture(state="rx")

    mon = RadioStatusMonitor("http://12.0.0.1", cache_seconds=60.0)
    monkeypatch.setattr(mon, "_fetch", fetch)
    assert mon.busy() is True
    assert mon.busy() is True
    assert len(calls) == 1
