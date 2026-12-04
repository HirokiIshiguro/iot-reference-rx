"""Collect header metadata from the lanbenchd peer during RX671 TLS SOURCE."""
from contextlib import contextmanager
from pathlib import Path
import subprocess
import tempfile
import time


FIELDS = (
    "frame.time_epoch", "eth.src", "eth.dst", "ip.src", "ip.dst", "tcp.srcport", "tcp.dstport",
    "tcp.seq_raw", "tcp.ack_raw", "tcp.len", "tcp.flags", "tcp.window_size_value",
    "tcp.window_size", "tcp.analysis.retransmission",
)
SSH = Path.home() / ".ssh"
CAPTURE_COMMAND = (
    "ssh", "-T", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
    "-o", "StrictHostKeyChecking=yes", "-o", "IdentitiesOnly=yes",
    "-o", f"UserKnownHostsFile={SSH / 'rxci-lanbench-peer.known_hosts'}",
    "-i", str(SSH / "rxci-lanbench-capture"), "gitlab-runner@192.168.10.103", "capture-rx671-source",
)


def stop_capture(process):
    process.stdin.close()
    try:
        process.wait(timeout=8)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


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
                if pcap.stat().st_size >= 24:
                    arguments = ["tshark", "-n", "-r", str(pcap), "-T", "fields", "-E", "header=y"]
                    for field in FIELDS:
                        arguments.extend(("-e", field))
                    try:
                        with (repo / "peer-tcp.tsv").open("w", encoding="utf-8") as output:
                            result = subprocess.run(arguments, cwd=directory, stdout=output, stderr=log, timeout=25)
                        if result.returncode:
                            print(f"Peer TCP header extraction exited with {result.returncode}", file=log)
                    except (OSError, subprocess.TimeoutExpired) as error:
                        print(f"Peer TCP header extraction failed: {error}", file=log)
