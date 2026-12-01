# Codec evaluation — takproto vs TAKPacket-SDK

Status: **decided and implemented 2026-11-30.** Relicensed to GPL-3.0-or-later;
`takpacket` is available as an opt-in backend. `takproto` remains the default
until the two-radio on-air path is proven.

## Question

Can we shrink the on-air CoT payload? Two candidates were considered.

### Rejected: `libcotshrink`

`paulmandal/libcotshrink` (MIT, Android AAR `com.paulmandal.atak:libcotshrink`).
Written for `atak-forwarder`. Its API consumes `CotEvent` objects from the ATAK
SDK, so it only runs **inside an ATAK plugin process**.

`dmr-cot` is Python, runs on the LAN beside ATAK, and only ever sees CoT **XML
over UDP** on 239.2.3.1:6969. There is no JVM and no `CotEvent` to hand it.
Using it would mean a JVM sidecar or a Python reimplementation of an
ATAK-plugin-specific codec that both ends must then speak. Last Maven publish
was ~2023.

Side note recorded for later: an ATAK-CIV plugin **cannot be self-signed**.
tak.gov holds the whitelisted signing key and signs submitted builds; a
self-signed APK will not load into Play Store ATAK-CIV. Open source plus public
releases is achievable (`atak-forwarder` does it) but the signing step is not
ours. Moot for the TAKPacket path, which needs no plugin at all.

### Candidate: `meshtastic/TAKPacket-SDK`

CoT XML -> `TAKPacketV2` protobuf + zstd **dictionary** compression.
Python package `meshtastic-tak` v0.11.0, Python >= 3.9, deps `protobuf>=5.29`
and `zstandard>=0.23`. Bindings also exist for Kotlin, Swift, C#, TypeScript.

```python
from meshtastic_tak import CotXmlParser, CotXmlBuilder, TakCompressor, CotMeshSanitizer
clean   = CotMeshSanitizer.strip_non_essential_for_mesh(
          CotMeshSanitizer.normalize_cot_xml(xml))
payload = TakCompressor().compress(CotXmlParser().parse(clean))   # [flags][zstd body]
```

Shape maps cleanly onto `codec.py`'s `xml_to_wire` / `wire_to_xml`.
`CotXmlBuilder` rebuilds XML on the receive side.

## Measured results

Real ATAK-shaped CoT, measured locally — not README claims.

| message | raw XML | takproto (current) | TAKPacket | saved | msgs/min now | msgs/min after |
|---|---|---|---|---|---|---|
| PLI (takv/contact/group/status/track/precisionlocation) | 659 B | 261 B | **69 B** | 73.6% | 4.3 | **16.2** |
| GeoChat | 828 B | 172 B | **97 B** | 43.6% | 6.5 | **11.5** |
| hostile marker | 663 B | 415 B | **122 B** | 70.6% | 2.7 | **9.1** |

Roundtrip verified: `compress` -> `decompress` returns a well-formed `TAKPacketV2`.

### Why this matters more than it first looked

An earlier read of this said the codec was not the binding constraint, because
261 B fits easily inside the 558 B usable payload. **That reasoning was wrong.**
Fitting was never the issue. Per `airtime.py`, airtime is *linear* in payload
bytes and the 10% duty-cycle governor is the brake, so bytes convert to
throughput 1:1.

Derivation: 558 B ~= 3.0 s unconfirmed => 5.38 ms/byte. 10% duty = 6.0 s/min.
`min_gap_seconds` 1.5 (ceiling 40/min, not binding) and `min_item_interval`
30 s per UID still apply on top.

Net: roughly **3.8x more position reports per minute** on the same channel.

The 225 B design cap of TAKPacket is well under our 558 B budget, so this path
never fragments. Both ends share the zstd dictionary; we control both ends, and
the flags byte carries dictionary version.

## Resolved — license

`meshtastic-tak` is **GPL-3.0-or-later**. `dmr-cot` is **MIT**
(`Copyright (c) 2026 Chicago Offline`).

**Chosen: relicense `dmr-cot` to GPL-3.0-or-later** (Eric, 2026-11-30).
Chicago Offline is the sole copyright holder, and MIT is GPL-3 compatible, so
no third-party permission was needed. `pytak`/`takproto` (Apache-2.0) and
RadioFoundry (MIT) all remain compatible.

The rejected alternative was staying MIT with a lazy-imported optional backend
kept out of `pyproject` dependencies. Recorded because it will come up again:
the FSF treats dynamic linking as derivative, so that is the
contested-but-common pattern, not a clean dodge.

`meshtastic-tak` is **not on PyPI**. v0.11.0 installs from the repo's
`python/` subdirectory, so the extra carries a PEP 508 direct URL.

## As implemented

```
pip install '.[takpacket]'
dmr-cot run --dmr-id 3207125 --codec takpacket
```

- `codec.set_backend()` / `get_backend()` select the **encode** path.
  `--codec` defaults to `takproto`.
- **Decode sniffs the frame** and accepts either format no matter how the
  receiver is configured. takproto Mesh frames open with `0xBF`; TAKPacket
  opens with a flags byte that is a dictionary id (`0x00`-`0x3C`) or one of
  `0xFD`/`0xFE`/`0xFF`. The ranges cannot collide, which is what makes a
  staged changeover safe — one radio can be rebuilt before the other.
- Encode failures **fall back to takproto rather than dropping traffic**, same
  posture as the existing XML fallback.
- A takpacket frame that somehow started `0xBF` would be undecodable at the
  far end, so the encoder refuses it and falls back.

Sizes through the real `dmr_cot.codec` path (not the standalone bench):

| sample | XML | takproto | takpacket | saved |
|---|---|---|---|---|
| PLI | 623 B | 258 B | **68 B** | 73.6% |
| marker | 378 B | 142 B | **62 B** | 56.3% |

Covered by `tests/test_codec.py`, which skips cleanly when the extra is absent.
The size win itself is asserted, so a silent regression fails the suite.

## Still to do

Prove the two-radio on-air path before making `takpacket` the default.
`ARCHITECTURE.md` still lists that link as unverified; do not change two
variables at once.

## Reproducing

```
git clone --depth 1 https://github.com/meshtastic/TAKPacket-SDK.git /tmp/TAKPacket-SDK
python3 -m venv /tmp/takbench
/tmp/takbench/bin/pip install takproto /tmp/TAKPacket-SDK/python
/tmp/takbench/bin/python /tmp/takbench_run.py
```

Bench script lives at `/tmp/takbench_run.py` (scratch — recreate from the
snippet above if cleared).
