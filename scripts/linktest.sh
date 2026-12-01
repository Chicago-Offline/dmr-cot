#!/bin/bash
# linktest.sh - bring up the RadioFoundry PPP link and prove the local half.
#
# TRANSMITS NOTHING. Everything here stays on the cable: the radio answers at
# its own 12.x.y.z address over PPP, and the status page on :80 is host-link
# only and never crosses RF. Safe on any channel, including receive-only ones.
#
#   sudo ./scripts/linktest.sh [/dev/cu.usbserial-XXXX]

set -u

DEV="${1:-/dev/cu.usbserial-2110}"
RF_PPP="${RF_PPP:-$HOME/src/RadioFoundry/tools/rfoundry_ppp.sh}"

if [ "$(id -u)" -ne 0 ]; then
  echo "need root for pppd: sudo $0 $DEV" >&2
  exit 1
fi

if [ ! -e "$DEV" ]; then
  echo "no such device: $DEV" >&2
  echo "available:" >&2
  ls -1 /dev/cu.* 2>/dev/null | sed 's/^/  /' >&2
  exit 1
fi

if [ ! -x "$RF_PPP" ]; then
  echo "rfoundry_ppp.sh not found or not executable: $RF_PPP" >&2
  exit 1
fi

echo "== bringing up PPP on $DEV =="
"$RF_PPP" "$DEV" || echo "(ppp script returned $? - continuing to look for an interface)"

echo
echo "== waiting for a ppp interface =="
IFACE=""
for _ in $(seq 1 20); do
  for candidate in $(ifconfig -l | tr ' ' '\n' | grep '^ppp'); do
    if ifconfig "$candidate" 2>/dev/null | grep -q 'inet '; then
      IFACE="$candidate"
      break 2
    fi
  done
  sleep 1
done

if [ -z "$IFACE" ]; then
  echo "no ppp interface came up. Things to check:" >&2
  echo "  - radio powered on and cable fully seated" >&2
  echo "  - another pppd already running: pgrep -fl pppd" >&2
  echo "  - hang up a stale link: sudo $RF_PPP --stop" >&2
  exit 1
fi

echo "interface: $IFACE"
ifconfig "$IFACE"

LOCAL=$(ifconfig "$IFACE" | awk '/inet /{print $2; exit}')
RADIO=$(ifconfig "$IFACE" | awk '/inet /{print $4; exit}')

echo
echo "== addresses =="
echo "  host  (this Mac) : $LOCAL"
echo "  radio            : $RADIO"

DMRID=$(echo "$RADIO" | awk -F. '{print ($2 * 65536) + ($3 * 256) + $4}')
echo "  radio DMR ID     : $DMRID"

echo
echo "== ping the radio over the cable (no RF) =="
ping -c 3 -t 5 "$RADIO"

echo
echo "== GET http://$RADIO/status =="
curl -sS --max-time 5 "http://$RADIO/status"
echo

echo
echo "Done. Nothing was transmitted."
echo "Hang up with: sudo $RF_PPP --stop"
