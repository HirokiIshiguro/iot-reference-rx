"""Collect header metadata from the lanbenchd peer during RX671 TLS SOURCE."""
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
# Addresses alone do not prove overlapping transfers, and a plain TCP connection
# opened before the capture leaves no SYN to find.
SHARED = ("WARNING: several clients used the lanbenchd peer during the capture "
          "(their transfers may not overlap; check the times in peer-tcp.tsv)")


def peer_clients(table):
    """List the addresses that talked to the peer. The board should be the only one."""
    with table.open(encoding="utf-8", newline="") as rows:
        pairs = [(row["ip.src"], row["ip.dst"]) for row in csv.DictReader(rows, delimiter="\t")]
    return sorted({address for pair in pairs for address in pair if address} - {PEER})


def stop_capture(process):
    process.stdin.close()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def extract_clients(pcap, table, log):
    """Write the header fields to table and return its clients, or none if that failed."""
    arguments = ["tshark", "-n", "-r", str(pcap), "-T", "fields", "-E", "header=y"]
    for field in FIELDS:
        arguments.extend(("-e", field))
    try:
        with table.open("w", encoding="utf-8") as output:
            result = subprocess.run(arguments, cwd=pcap.parent, stdout=output, stderr=log, timeout=25)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"Peer TCP header extraction failed: {error}", file=log)
        return []
    if result.returncode:
        print(f"Peer TCP header extraction exited with {result.returncode}", file=log)
        return []
    clients = peer_clients(table)
    if not clients:
        print("Peer capture holds no lanbenchd packets", file=log)
    return clients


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
                stop_capture(process)
                clients = []
                if pcap.stat().st_size >= 24:
                    clients = extract_clients(pcap, repo / "peer-tcp.tsv", log)
                if not clients:
                    print(NO_CAPTURE, flush=True)
                elif len(clients) > 1:
                    print(f"{SHARED}: {', '.join(clients)}", flush=True)
