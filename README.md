# dmr-cot

Cursor-on-Target over DMR packet data, through [RadioFoundry](https://radiofoundry.org)'s
IP gateway. Open source end to end — no signed ATAK plugin required.

```
ATAK (WiFi/LAN) <--CoT XML/UDP--> dmr-cot <--protobuf/UDP--> radio (PPP) ))) DMR )))
```

ATAK never knows DMR is involved. It sees an ordinary network CoT feed, which is
the whole trick: a plugin would have to be signed by the tak.gov pipeline to load
in Play-Store ATAK-CIV, and a bridge does not.

## Why this exists

[takRF-DMR](https://takrf.com/dmr/) already does this and does it well, but the
plugin is closed source. RadioFoundry itself is MIT, and its `DMR_IP_GATEWAY`
puts real IPv4 over DMR packet data, so the transport was already open. Only the
glue was missing.

## Addressing

RadioFoundry derives IPv4 from 24-bit DMR IDs:

| What | Address |
|---|---|
| The radio | `12.x.y.z` from its DMR ID |
| The host on that radio | `13.x.y.z` from the same ID |
| A talkgroup | `225.x.y.z` from the talkgroup number |

```
$ dmr-cot addr 3207125
radio     12.48.239.213
host      13.48.239.213
```

> **Every radio on the link needs its own DMR ID.** Two radios sharing one ID
> collapse to the same address and the link cannot route.

## Airtime is the whole design problem

From the RadioFoundry manual: the link carries packets up to 586 bytes, of which
558 are usable UDP payload, and **a full-size packet holds the channel for about
3 seconds — 4 if sent confirmed.**

A single CoT XML position report is roughly 1 kB. Unshaped, ATAK will trivially
ask for more airtime than exists, and a DMR slot has no backpressure to push
back with. So:

1. Everything on air is **TAK protobuf** (`takproto`), not XML.
2. Every transmission passes an **airtime governor** with four independent brakes:
   duty cycle, pacing, per-UID rate limiting, and listen-before-talk.

```
$ dmr-cot budget 558
558 bytes -> ~3.00 s of channel time
at 10% duty that is one every 30 s
```

Per-UID rate limiting matters more than it sounds: ATAK re-emits the same marker
continuously while it is being dragged around the map.

## Install

```sh
pip install -e ".[dev]"
```

## Use

Bring up the link to the radio (see [docs/LINK-BRINGUP.md](docs/LINK-BRINGUP.md)),
then:

```sh
# shape and log, never transmit -- always start here
dmr-cot run --dmr-id 3207125 --peer 3207126 --dry-run -v

# for real, to a talkgroup
dmr-cot run --dmr-id 3207125 --talkgroup 3100
```

In ATAK: nothing. Mesh SA on `239.2.3.1:6969` is picked up as-is.

## Status

Early. The airtime model and addressing are derived from the RadioFoundry manual
and unit-tested against its worked examples; the on-air path has not yet been
proven between two radios. See `docs/ARCHITECTURE.md` for what is verified and
what is assumed.

## Codec

Default is `takproto` (TAK protobuf, Mesh). The optional `takpacket` backend
uses TAKPacketV2 + zstd dictionary compression and is roughly 3.8x smaller on
the wire, which converts straight into throughput because airtime is linear in
payload bytes:

```
pip install '.[takpacket]'
dmr-cot run --dmr-id 3207125 --codec takpacket
```

Receivers decode **both** formats regardless of this setting, so radios can be
upgraded one at a time. `takproto` stays the default until the two-radio
on-air path is verified. See [docs/CODEC-EVAL.md](docs/CODEC-EVAL.md).

## License

**GPL-3.0-or-later.** See [LICENSE](LICENSE).

Relicensed from MIT on 2026-11-30 (sole copyright holder: Chicago Offline) so
that the bridge can link `meshtastic-tak` from
[TAKPacket-SDK](https://github.com/meshtastic/TAKPacket-SDK), which is
GPL-3.0-or-later. That codec cuts a position report from 261 B to 69 B on the
wire — see [docs/CODEC-EVAL.md](docs/CODEC-EVAL.md).

Dependencies: RadioFoundry is MIT. `pytak` and `takproto` are Apache-2.0.
All are GPL-3 compatible.
