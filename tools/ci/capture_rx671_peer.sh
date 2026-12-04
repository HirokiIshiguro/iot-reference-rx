#!/bin/sh
# Forced SSH command on the lanbenchd peer. No caller-supplied arguments.
# Closing SSH stdin stops just this capture. The caps also cover a vanished runner.
exec 3<&0
/usr/bin/dumpcap -q -p -i eth0 -P -s 128 -a duration:360 -a filesize:4096 \
    -f 'tcp port 5443 and host 192.168.10.112 and host 192.168.10.212' -w - </dev/null &
capture=$!
trap 'kill -INT "$capture" 2>/dev/null || :; wait "$capture"' EXIT
trap 'exit 1' HUP INT TERM
IFS= read -r _ <&3 || :
