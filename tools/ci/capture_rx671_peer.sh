#!/bin/sh
# Forced SSH command on the lanbenchd peer. No caller-supplied arguments.
# Closing SSH stdin stops just this capture. The caps also cover a vanished runner.
# TLS: every header. Plain TCP: only where connections open and close, which is
# enough to time another client of the peer. The board address comes from DHCP.
exec 3<&0
/usr/bin/dumpcap -q -p -i eth0 -P -s 128 -a duration:360 -a filesize:16384 \
    -f 'host 192.168.10.212 and (tcp port 5443 or (tcp port 5001 and tcp[tcpflags] & (tcp-syn|tcp-fin|tcp-rst) != 0))' -w - </dev/null &
capture=$!
trap 'kill -INT "$capture" 2>/dev/null || :; wait "$capture"' EXIT
trap 'exit 1' HUP INT TERM
IFS= read -r _ <&3 || :
