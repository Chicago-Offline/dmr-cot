# Architecture

## Verified against the RadioFoundry manual

- `12.x.y.z` radio / `13.x.y.z` host / `225.x.y.z` talkgroup, from 24-bit DMR IDs.
  Worked example in the manual (ID 9991234 -> 12.152.116.66) is a unit test.
- Link MTU 586 bytes, PPP MRU 584, 558 bytes of usable UDP payload (556 over PPP).
- A full-size packet holds the channel ~3 s, ~4 s confirmed.
- A packet that cannot go out within 2 s is dropped by the radio.
- TCP services (`:80` status and front panel, `:8001` KISS, `:4532` rigctld,
  TFTP, SNMP) are **host-link only and never cross RF**. Only IPv4 datagrams —
  UDP, ICMP, ARP — go over the air. This is why the bridge is UDP, not a socket.
- By default the radio carries only `12.x.y.z` and `225.x.y.z`. Anything else is
  dropped unless a gateway radio is configured under
  *Settings > Connections > Data services > IP gateway*.

## Verified on hardware

- **`/status` receive state.** Captured 2026-11-30 from a DM-32UV on
  RadioFoundry `62db1bae` over PPP. The `state` field comes from the firmware
  table in `core/net/http.c`: `idle | rx | tx | tx_denied`, or `?` when the
  index is out of range. `status.py` treats `rx`, `tx` and `tx_denied` as busy
  and `idle` as clear. Any other value is unknown, and by default the carrier
  sense fails open on it rather than guessing. The capture is a fixture in
  `tests/test_status.py`.

## Assumed, needs confirming on hardware

- Whether confirmed or unconfirmed data is the right default for CoT. Unconfirmed
  is cheaper; CoT is already idempotent and re-sent on a timer.
- Behaviour of `225.x.y.z` group sends versus per-peer unicast at more than two
  nodes. Unicast cost scales linearly and will exhaust the duty budget fast.

## Layout

| Module | Role |
|---|---|
| `addressing.py` | DMR ID <-> IPv4, both directions |
| `airtime.py` | the governor: duty, pacing, per-UID rate, LBT |
| `status.py` | carrier sense off the radio's own status page |
| `codec.py` | CoT XML <-> TAK protobuf, with XML fallback |
| `bridge.py` | the two datagram paths |
| `cli.py` | `addr`, `budget`, `run` |

## Deliberate non-goals

- No ATAK plugin. A plugin needs tak.gov signing; a network feed does not.
- No voice. RadioFoundry already does voice.
- No TAK server. Point `taky` or FreeTAKServer at the bridge if you want one.
