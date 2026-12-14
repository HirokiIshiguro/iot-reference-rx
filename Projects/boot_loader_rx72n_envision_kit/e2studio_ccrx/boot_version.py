"""Generate ROM identity before the HardwareDebug compilation."""
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess
import sys

PROJECT = Path(__file__).resolve().parent


def revision(root):
    if not (root / ".git").exists():
        return "unknown"
    sha = subprocess.check_output(["git", "-C", root, "rev-parse", "HEAD"], text=True).strip()
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Expected a full Git commit ID")
    return sha[:12]


def generate(project, consumer, now):
    core = revision((project / "lib/rx_bootloader").resolve())
    parent = revision(consumer)
    build = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if parent != "unknown":
        build += ".g" + parent
        if subprocess.check_output(["git", "-C", consumer, "status", "--porcelain", "--ignore-submodules=none"]):
            build += ".dirty"
    output = project / "HardwareDebug/boot_version.h"
    output.write_text(f'#define RX_BOOTLOADER_COMMIT "{core}"\n'
                      f'#define RX_BOOTLOADER_BUILD "{build}"\n', encoding="ascii")


if __name__ == "__main__":
    # A consumer building a temporary project may supply its own source tree.
    generate(PROJECT, Path(sys.argv[1]) if len(sys.argv) > 1 else PROJECT.parents[2], datetime.now(timezone.utc))
