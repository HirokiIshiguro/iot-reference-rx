#!/bin/sh
# Forced SSH command on the lanbenchd peer. No caller-supplied arguments.
# Closing SSH stdin stops just this capture. The caps also cover a vanished runner.
# This script ends with the capture, so that the runner notices when a cap was reached.
# TLS of the board: every header. Everything else: only where connections open and
# close, which is enough to time another client and keeps the RX72N benchmarks from
# using up the size cap. DHCP can change the address of the board, not its MAC.
board=34:90:ea:ae:2f:36
exec 3<&0
/usr/bin/dumpcap -q -p -i eth0 -P -s 128 -a duration:360 -a filesize:16384 \
    -f "host 192.168.10.212 and ((ether host $board and tcp port 5443) or \
        ((tcp port 5001 or tcp port 5443) and tcp[tcpflags] & (tcp-syn|tcp-fin|tcp-rst) != 0))" -w - </dev/null &
capture=$!
{ IFS= read -r _ <&3 || :; kill -INT "$capture"; } >/dev/null 2>&1 &
stopper=$!
trap 'kill "$stopper" 2>/dev/null || :; kill -INT "$capture" 2>/dev/null || :; wait "$capture"' EXIT
trap 'exit 1' HUP INT TERM
wait "$capture"
