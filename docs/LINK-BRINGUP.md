# Bringing up the link

## 1. Confirm distinct DMR IDs

Each radio on the link must have its own ID, because the gateway derives the
IPv4 address from it. Two radios on one ID both answer to `12.<same>` and
nothing routes.

```sh
dmr-cot addr <id>   # per radio, confirm the addresses differ
```

## 2. Bring up PPP (radios reached over a serial programming cable)

The DM-32UV has no USB network adapter, so PPP over the CH340 programming
cable is the path. `pppd` ships with macOS.

```sh
sudo ~/src/RadioFoundry/tools/rfoundry_ppp.sh /dev/cu.usbserial-XXXX   # macOS
sudo ~/src/RadioFoundry/tools/rfoundry_ppp.sh /dev/ttyUSB0             # Linux
sudo ~/src/RadioFoundry/tools/rfoundry_ppp.sh --stop                   # hang up
```

The radio switches itself into PPP when `pppd` starts; `--stop` sends an LCP
Terminate and the cable goes back to programming. The script adds routes for
other radios (`12.0.0.0/8`), their hosts (`13.0.0.0/8`) and talkgroups
(`225.0.0.0/8`). Throughput is about 10 KB/s at 115200.

Radios with a real USB network adapter (DM-1701, MD-380, MD-UV380, MD-9600)
skip this: turn on **Tools > USB network** and DHCP does the same job.

## 3. Prove the local half — no RF

```sh
ifconfig ppp7
ping -c3 12.<your id>              # the radio itself, over the cable
curl http://12.<your id>/status    # JSON status, also the LBT source
open http://12.<your id>/          # front panel in a browser
```

This costs no airtime. If `/status` answers, carrier sense works.

## 4. Prove the air half — this transmits

Antenna or dummy load on **both** radios first.

```sh
ping -c3 12.<other radio id>
```

Expect seconds of latency, not milliseconds. A packet that can't go out within
2 s is dropped by the radio.

## 5. Bridge, dry run first

```sh
dmr-cot run --dmr-id <mine> --peer <theirs> --dry-run -v
```

Watch the suppression reasons before letting it key up.
