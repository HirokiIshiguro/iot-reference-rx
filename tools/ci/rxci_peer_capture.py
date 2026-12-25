"""Collect header metadata from the lanbenchd peer during RX671 TLS SOURCE."""
from collections import Counter
from contextlib import contextmanager
import csv
from pathlib import Path
import subprocess
import tempfile
import time


FIELDS = (
    "frame.time_epoch", "eth.src", "eth.dst", "ip.src", "ip.dst", "tcp.srcport", "tcp.dstport",
    "tcp.seq_raw", "tcp.ack_raw", "tcp.len", "tcp.flags", "tcp.window_size_value",
    "tcp.window_size", "tcp.analysis.retransmission",
)
PEER = "192.168.10.212"
SSH = Path.home() / ".ssh"
# No account name: every runner host uses the same one, so ssh takes the local account.
CAPTURE_COMMAND = (
    "ssh", "-T", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
    "-o", "StrictHostKeyChecking=yes", "-o", "IdentitiesOnly=yes",
    "-o", f"UserKnownHostsFile={SSH / 'rxci-lanbench-peer.known_hosts'}",
    "-i", str(SSH / "rxci-lanbench-capture"), "192.168.10.103", "capture-rx671-source",
)
NO_CAPTURE = "WARNING: no usable TCP capture from the lanbenchd peer; see peer-capture.log"
CUT_SHORT = "WARNING: the TCP capture ended before the measurement; it shows only the first part"
SHARED = "WARNING: several clients were connected to the lanbenchd peer at the same time"
FIN, SYN, RST = 0x01, 0x02, 0x04


def peer_use(table):
    """Return the clients of the peer and the seconds when two or more were connected.

    A connection whose opening or closing is missing counts from the first or up to
    the last packet of the capture. One that shows neither cannot be seen at all.
    An opening after a closing starts another connection, even from the same port.
    """
    packets = []
    with table.open(encoding="utf-8", newline="") as rows:
        for row in csv.DictReader(rows, delimiter="\t"):
            side, other = ("src", "dst") if row["ip.dst"] == PEER else ("dst", "src")
            connection = row[f"ip.{side}"], row[f"tcp.{side}port"], row[f"tcp.{other}port"]
            packets.append((float(row["frame.time_epoch"]), int(row["tcp.flags"], 16), connection))
    if not packets:
        return [], 0.0
    packets.sort(key=lambda packet: packet[0])
    first, last = packets[0][0], packets[-1][0]
    opened, closed, changes = {}, {}, []
    for moment, flags, connection in packets:
        if flags & SYN and connection in closed:
            changes.append((opened.pop(connection), 1, connection[0]))
            changes.append((closed.pop(connection), -1, connection[0]))
        opened.setdefault(connection, moment if flags & SYN else first)
        if flags & (FIN | RST):
            closed[connection] = moment
    for connection, start in opened.items():
        changes.append((start, 1, connection[0]))
        changes.append((closed.get(connection, last), -1, connection[0]))
    active, shared, previous = Counter(), 0.0, first
    for moment, change, client in sorted(changes):
        if sum(count > 0 for count in active.values()) > 1:
            shared += moment - previous
        active[client] += change
        previous = moment
    return sorted(active), shared


def stop_capture(process):
    process.stdin.close()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def extract_use(pcap, table, log):
    """Write the header fields to table and return peer_use(), or no clients if that failed."""
    arguments = ["tshark", "-n", "-r", str(pcap), "-T", "fields", "-E", "header=y"]
    for field in FIELDS:
        arguments.extend(("-e", field))
    try:
        with table.open("w", encoding="utf-8") as output:
            result = subprocess.run(arguments, cwd=pcap.parent, stdout=output, stderr=log, timeout=25)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"Peer TCP header extraction failed: {error}", file=log)
        return [], 0.0
    if result.returncode:
        print(f"Peer TCP header extraction exited with {result.returncode}", file=log)
        return [], 0.0
    try:
        clients, shared = peer_use(table)
    except Exception as error:  # A diagnostic failure must never replace the measurement result.
        print(f"Peer TCP headers are not readable: {error!r}", file=log)
        return [], 0.0
    if not clients:
        print("Peer capture holds no lanbenchd packets", file=log)
    return clients, shared


@contextmanager
def capture_peer(repo):
    """Keep only TCP fields in artifacts and leave the benchmark verdict independent."""
    with tempfile.TemporaryDirectory(dir=repo, prefix="peer-capture-") as directory:
        pcap = Path(directory) / "peer.pcap"
        with (repo / "peer-capture.log").open("w", encoding="utf-8") as log, pcap.open("wb") as packets:
            try:
                process = subprocess.Popen(CAPTURE_COMMAND, stdin=subprocess.PIPE, stdout=packets, stderr=log)
            except OSError as error:
                print(f"Peer capture could not start: {error}", file=log, flush=True)
                print(NO_CAPTURE, flush=True)
                yield
                return
            try:
                deadline = time.monotonic() + 8
                while pcap.stat().st_size < 24 and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.05)
                if pcap.stat().st_size < 24:
                    print("Peer capture did not open eth0 before observation", file=log, flush=True)
                yield
            finally:
                cut_short = process.poll() is not None
                stop_capture(process)
                clients, shared = [], 0.0
                if pcap.stat().st_size >= 24:
                    clients, shared = extract_use(pcap, repo / "peer-tcp.tsv", log)
                if not clients:
                    print(NO_CAPTURE, flush=True)
                elif cut_short:
                    print(CUT_SHORT, flush=True)
                if shared:
                    print(f"{SHARED} for {shared:.1f} s: {', '.join(clients)}", flush=True)
