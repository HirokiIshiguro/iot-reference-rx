"""Release number of a firmware image: its version x.y.z as one number, 0xXXYYZZZZ.

It is in the signed part of the image. The application and the boot loader accept an update only when its number is
larger than the one of the running image.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

LIMITS = (0xFF, 0xFF, 0xFFFF)       # the fields of AppVersion32_t


def release_number(version: str) -> int:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    fields = [int(part) for part in match.groups()] if match else []
    if not fields or not any(fields) or any(field > limit for field, limit in zip(fields, LIMITS)):
        raise ValueError(f"{version!r} is not a version from 0.0.1 to 255.255.65535")
    major, minor, build = fields
    return major << 24 | minor << 16 | build


def project_version(project: Path) -> str:
    """The version x.y.z that demo_config.h of an application project sets."""
    text = (Path(project) / "src/frtos_config/demo_config.h").read_text(encoding="utf-8")
    fields = [re.search(rf"^\s*#define\s+APP_VERSION_{name}\s+(\d+)", text, re.M) for name in ("MAJOR", "MINOR", "BUILD")]
    if not all(fields):
        raise ValueError(f"{project}: demo_config.h does not set APP_VERSION_MAJOR, _MINOR and _BUILD")
    return ".".join(field.group(1) for field in fields)


def application_release(app_mot: Path) -> int:
    """Release number of an application: the version in the project that built the file."""
    return release_number(project_version(Path(app_mot).resolve().parents[1]))


if __name__ == "__main__":
    print(application_release(Path(sys.argv[1])))
