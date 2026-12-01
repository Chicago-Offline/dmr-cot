# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Chicago Offline

"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys

from .addressing import host_addr, radio_addr, talkgroup_addr
from .airtime import AirtimeGovernor, AirtimePolicy, estimate_seconds
from .bridge import Bridge, BridgeConfig
from .codec import BACKENDS, DEFAULT_BACKEND, set_backend
from .status import DEFAULT_BASE_URL, RadioStatusMonitor, fetch_status


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dmr-cot", description="CoT over DMR packet data")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("addr", help="show the gateway addresses for a DMR ID")
    a.add_argument("dmr_id", type=int)

    b = sub.add_parser("budget", help="estimate airtime for a payload size")
    b.add_argument("bytes", type=int)
    b.add_argument("--confirmed", action="store_true")

    s = sub.add_parser("status", help="read /status from the radio over the USB/PPP link")
    s.add_argument("--dmr-id", type=int, help="derive the radio address from this DMR ID")
    s.add_argument("--url", help="explicit base URL (overrides --dmr-id)")
    s.add_argument("--json", action="store_true", help="dump the raw document")

    r = sub.add_parser("run", help="run the bridge")
    r.add_argument("--dmr-id", type=int, required=True, help="this radio's DMR ID")
    r.add_argument("--talkgroup", type=int, help="talkgroup to send to")
    r.add_argument("--peer", type=int, action="append", default=[], help="peer DMR ID (repeatable)")
    r.add_argument("--duty", type=float, default=0.10, help="max airtime fraction (default 0.10)")
    r.add_argument("--pli-interval", type=float, default=60.0)
    r.add_argument("--item-interval", type=float, default=30.0)
    r.add_argument(
        "--local-group",
        default=None,
        help="ATAK SA multicast group to join (default 239.2.3.1)",
    )
    r.add_argument(
        "--local-port",
        type=int,
        default=None,
        help="ATAK SA UDP port (default 6969). Give each bridge its own port when two run on one host.",
    )
    r.add_argument(
        "--codec",
        choices=BACKENDS,
        default=DEFAULT_BACKEND,
        help=(
            "on-air encoding (default takproto). 'takpacket' is ~3.8x smaller "
            "but needs the takpacket extra; decoding accepts both either way"
        ),
    )
    r.add_argument("--no-lbt", action="store_true", help="skip carrier sense")
    r.add_argument("--dry-run", action="store_true", help="shape and log, never transmit")
    r.add_argument(
        "--force",
        action="store_true",
        help="transmit even if the radio is not on a DMR amateur channel (you are the control operator)",
    )
    r.add_argument("-v", "--verbose", action="store_true")
    return p


def _base_url(args) -> str:
    if getattr(args, "url", None):
        return args.url
    if getattr(args, "dmr_id", None):
        return f"http://{radio_addr(args.dmr_id)}"
    return DEFAULT_BASE_URL


def _cmd_status(args) -> int:
    url = _base_url(args)
    try:
        status = fetch_status(url)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"could not read {url}/status: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(status.raw, indent=2, sort_keys=True))
        return 0

    print(status.summary())
    busy = status.busy
    print("channel   " + {True: "BUSY", False: "clear", None: "unknown"}[busy])
    blockers = status.transmit_blockers()
    if blockers:
        print("TX        REFUSED")
        for b in blockers:
            print(f"          - {b}")
        return 2
    print("TX        ok (dmr, in band)")
    return 0


def _preflight(args) -> int:
    """Refuse to key the radio unless it is on a DMR amateur channel."""
    if args.dry_run:
        return 0
    url = f"http://{radio_addr(args.dmr_id)}"
    log = logging.getLogger(__name__)
    try:
        status = fetch_status(url)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        if args.force:
            log.warning(
                "preflight could not read %s/status (%s); --force given, continuing", url, exc
            )
            return 0
        log.error(
            "preflight could not read %s/status (%s). Bring the link up, or use --dry-run.",
            url,
            exc,
        )
        return 1

    log.info("radio: %s", status.summary())
    blockers = status.transmit_blockers()
    if not blockers:
        return 0
    for b in blockers:
        log.error("preflight: %s", b)
    if args.force:
        log.warning("--force given; proceeding anyway. You are the control operator.")
        return 0
    log.error("refusing to transmit. Move the radio to a DMR channel in band, or use --dry-run.")
    return 1


async def _run(args) -> int:
    log = logging.getLogger(__name__)
    codec = getattr(args, "codec", DEFAULT_BACKEND)
    set_backend(codec)
    if codec != DEFAULT_BACKEND:
        log.info("codec: %s", codec)

    policy = AirtimePolicy(
        max_duty=args.duty,
        pli_interval=args.pli_interval,
        min_item_interval=args.item_interval,
    )
    monitor = None if args.no_lbt else RadioStatusMonitor(f"http://{radio_addr(args.dmr_id)}")
    governor = (
        AirtimeGovernor(policy=policy)
        if monitor is None
        else AirtimeGovernor(policy=policy, monitor=monitor)
    )
    # The host side of this radio's link. Pinning it keeps multicast egress on
    # the radio instead of WiFi, and lets two bridges share one bench host
    # without fighting over ("", 4242).
    overrides = {"link_addr": str(host_addr(args.dmr_id))}
    if getattr(args, "local_group", None):
        overrides["local_group"] = args.local_group
    if getattr(args, "local_port", None):
        overrides["local_port"] = args.local_port
    config = BridgeConfig(
        dmr_id=args.dmr_id,
        talkgroup=args.talkgroup,
        peers=tuple(args.peer),
        dry_run=args.dry_run,
        **overrides,
    )
    bridge = Bridge(config, governor)
    await bridge.start()
    try:
        while True:
            await asyncio.sleep(30)
            logging.getLogger(__name__).info("stats: %s", bridge.stats)
    except (KeyboardInterrupt, asyncio.CancelledError):
        return 0
    finally:
        bridge.close()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if getattr(args, "verbose", False) else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )

    if args.command == "addr":
        print(f"radio     {radio_addr(args.dmr_id)}")
        print(f"host      {host_addr(args.dmr_id)}")
        print(f"talkgroup {talkgroup_addr(args.dmr_id)}  (if read as a talkgroup number)")
        return 0

    if args.command == "budget":
        secs = estimate_seconds(args.bytes, confirmed=args.confirmed)
        print(f"{args.bytes} bytes -> ~{secs:.2f} s of channel time")
        print(f"at 10% duty that is one every {secs / 0.10:.0f} s")
        return 0

    if args.command == "status":
        return _cmd_status(args)

    rc = _preflight(args)
    if rc:
        return rc

    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
