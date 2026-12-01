"""Command line entry point."""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys

from .addressing import host_addr, radio_addr, talkgroup_addr
from .airtime import AirtimeGovernor, AirtimePolicy, estimate_seconds
from .bridge import Bridge, BridgeConfig
from .status import RadioStatusMonitor


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dmr-cot", description="CoT over DMR packet data")
    sub = p.add_subparsers(dest="command", required=True)

    a = sub.add_parser("addr", help="show the gateway addresses for a DMR ID")
    a.add_argument("dmr_id", type=int)

    b = sub.add_parser("budget", help="estimate airtime for a payload size")
    b.add_argument("bytes", type=int)
    b.add_argument("--confirmed", action="store_true")

    r = sub.add_parser("run", help="run the bridge")
    r.add_argument("--dmr-id", type=int, required=True, help="this radio's DMR ID")
    r.add_argument("--talkgroup", type=int, help="talkgroup to send to")
    r.add_argument("--peer", type=int, action="append", default=[], help="peer DMR ID (repeatable)")
    r.add_argument("--duty", type=float, default=0.10, help="max airtime fraction (default 0.10)")
    r.add_argument("--pli-interval", type=float, default=60.0)
    r.add_argument("--item-interval", type=float, default=30.0)
    r.add_argument("--no-lbt", action="store_true", help="skip carrier sense")
    r.add_argument("--dry-run", action="store_true", help="shape and log, never transmit")
    r.add_argument("-v", "--verbose", action="store_true")
    return p


async def _run(args) -> int:
    policy = AirtimePolicy(
        max_duty=args.duty,
        pli_interval=args.pli_interval,
        min_item_interval=args.item_interval,
    )
    monitor = None if args.no_lbt else RadioStatusMonitor(f"http://{radio_addr(args.dmr_id)}")
    governor = AirtimeGovernor(policy=policy) if monitor is None else AirtimeGovernor(
        policy=policy, monitor=monitor
    )
    config = BridgeConfig(
        dmr_id=args.dmr_id,
        talkgroup=args.talkgroup,
        peers=tuple(args.peer),
        dry_run=args.dry_run,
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

    try:
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
