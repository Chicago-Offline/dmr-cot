#!/bin/bash
# linktest.sh - bring up the RadioFoundry PPP link and prove the local half.
#
# TRANSMITS NOTHING. Everything here stays on the cable: the radio answers at
# its own 12.x.y.z address over PPP, and the status page on :80 is host-link
# only and never crosses RF. Safe on any channel, including receive-only ones.
#
#   sudo ./scripts/linktest.sh [/dev/cu.usbserial-XXXX]
#   sudo ./scripts/linktest.sh --stop
#
# Why this does not just call tools/rfoundry_ppp.sh: that script has no guard
# for the link going away between pppd coming up and the ifconfig read on the
# next line. When that happens it prints an empty radio address and all three
# route adds fail with "route: bad address: ppp7", which reads like a parsing
# bug but is really just a dead interface. (Observed 2026-11-30; the cause that
# time was the radio being unplugged mid-run, not a defect in that script.)
#
# This version is defensive about it: pppd runs with 'persist' so an unplug
# reconnects instead of ending the session, the interface is polled rather than
# assumed, routes are added only once an address exists, and pppd's own log is
# kept at $LOG so the next failure is diagnosable instead of guessed at.

set -u

IF=ppp7
UNIT=7
LOG=/tmp/rfoundry-ppp.log
PIDFILE=/tmp/rfoundry-ppp.pid

if [ "${1:-}" = "--stop" ]; then
  if [ -f "$PIDFILE" ]; then
    kill "$(cat "$PIDFILE")" 2>/dev/null && echo "hung up (pid $(cat "$PIDFILE"))"
    rm -f "$PIDFILE"
  fi
  pkill -f "pppd.*unit $UNIT" 2>/dev/null && echo "killed stray pppd"
  exit 0
fi

DEV="${1:-/dev/cu.usbserial-2110}"

[ "$(id -u)" -eq 0 ] || { echo "need root for pppd: sudo $0 $DEV" >&2; exit 1; }

if [ ! -e "$DEV" ]; then
  echo "no such device: $DEV" >&2
  ls -1 /dev/cu.* 2>/dev/null | sed 's/^/  /' >&2
  exit 1
fi

# Clear anything stale first - a half-dead pppd on the same unit is the most
# common reason a second attempt looks like a cable fault.
pkill -f "pppd.*unit $UNIT" 2>/dev/null && sleep 1

PPPD=$(command -v pppd || echo /usr/sbin/pppd)

echo "== starting pppd on $DEV (log: $LOG) =="
: > "$LOG"
# persist: keep the link up instead of exiting when it drops.
# debug: LCP/IPCP detail, which is what we need if this fails again.
nohup "$PPPD" "$DEV" 115200 noauth local nocrtscts noipdefault nodefaultroute \
  novj noccp lcp-echo-interval 10 lcp-echo-failure 3 unit $UNIT \
  nodetach persist maxfail 0 debug >>"$LOG" 2>&1 &
echo $! > "$PIDFILE"
echo "pppd pid $(cat "$PIDFILE")"

echo
echo "== waiting for $IF =="
RADIO=""
LOCAL=""
for i in $(seq 1 25); do
  if ifconfig "$IF" 2>/dev/null | grep -q 'inet '; then
    LOCAL=$(ifconfig "$IF" | awk '/inet /{print $2; exit}')
    RADIO=$(ifconfig "$IF" | awk '/inet /{print $4; exit}')
    [ -n "$RADIO" ] && break
  fi
  sleep 1
  printf '.'
done
echo

if [ -z "$RADIO" ]; then
  echo "no address on $IF after 25s. Last 25 lines of $LOG:" >&2
  tail -25 "$LOG" >&2
  echo >&2
  echo "pppd still running? $(pgrep -f "pppd.*unit $UNIT" | tr '\n' ' ')" >&2
  exit 1
fi

echo "== addresses =="
echo "  host  (this Mac) : $LOCAL"
echo "  radio            : $RADIO"
DMRID=$(echo "$RADIO" | awk -F. '{print ($2 * 65536) + ($3 * 256) + $4}')
echo "  radio DMR ID     : $DMRID"

echo
echo "== routes (other radios, their hosts, talkgroups) =="
for net in 12.0.0.0/8 13.0.0.0/8 225.0.0.0/8; do
  if route -q -n add -net "$net" -interface "$IF" 2>/dev/null; then
    echo "  added $net -> $IF"
  else
    echo "  $net not added (may already exist)"
  fi
done

echo
echo "== ping the radio over the cable (no RF) =="
ping -c 3 -t 5 "$RADIO"

echo
echo "== GET http://$RADIO/status =="
curl -sS --max-time 8 "http://$RADIO/status"
echo

echo
echo "Link is UP and will stay up. Nothing was transmitted."
echo "  stop with : sudo $0 --stop"
echo "  pppd log  : $LOG"
