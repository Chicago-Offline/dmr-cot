# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

from dmr_cot.airtime import AirtimeGovernor, AirtimePolicy, estimate_seconds


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t

    def advance(self, dt):
        self.t += dt


class BusyChannel:
    def busy(self):
        return True


def test_full_packet_is_three_seconds():
    # The manual: a full-size packet keeps the channel about 3 s, 4 s confirmed.
    assert estimate_seconds(558) == 3.0
    assert estimate_seconds(558, confirmed=True) == 4.0


def test_small_packets_are_cheap():
    assert estimate_seconds(100) < 0.7


def test_pacing_blocks_rapid_second_frame():
    clock = FakeClock()
    gov = AirtimeGovernor(clock=clock)
    assert gov.send_if_allowed(100, uid="a")
    assert not gov.send_if_allowed(100, uid="b")
    clock.advance(2.0)
    assert gov.send_if_allowed(100, uid="b")


def test_item_interval_suppresses_repeat_uid():
    clock = FakeClock()
    gov = AirtimeGovernor(clock=clock)
    assert gov.send_if_allowed(100, uid="marker-1")
    clock.advance(5.0)
    decision = gov.send_if_allowed(100, uid="marker-1")
    assert not decision
    assert "resent" in decision.reason
    clock.advance(30.0)
    assert gov.send_if_allowed(100, uid="marker-1")


def test_duty_cycle_caps_airtime():
    clock = FakeClock()
    gov = AirtimeGovernor(policy=AirtimePolicy(max_duty=0.10, min_gap_seconds=0.0))
    gov.clock = clock
    sent = 0
    for i in range(50):
        if gov.send_if_allowed(558, uid=f"u{i}"):
            sent += 1
        clock.advance(1.0)
    # 10% of a rolling 60 s window, 3 s per full packet: about 2 per window.
    assert 2 <= sent <= 4


def test_lbt_blocks_when_channel_busy():
    gov = AirtimeGovernor(monitor=BusyChannel())
    decision = gov.check(100)
    assert not decision
    assert "busy" in decision.reason
