#!/usr/bin/env python3
"""DeadZone GamingPlus - write the DEADZONE header/footer for the run page.

Presentation only: it never decides build, upload or release success. The
build itself prints the same banner through bin/logging.sh; this script exists
for the workflow's final summary step, which runs outside the ROM build.

Every value is read from the build's own metadata (bin/ddevice/*.txt, the
Version file, the device registry) or from the environment; a value that cannot
be determined is printed as Unknown, never invented.

Usage:
  deadzone_summary.py header  --root DIR [--builder NAME]
  deadzone_summary.py result  --status STATUS [--root DIR] [--size BYTES]
                              [--duration SECONDS] [--stage STAGE]
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

TAG = "[DEADZONE]"
RULE = TAG + "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
UNKNOWN = "Unknown"
RESULTS = {
    "success": "BUILD SUCCESSFUL",
    "failure": "BUILD FAILED",
    "cancelled": "BUILD CANCELLED",
}


def read(directory, name, default=UNKNOWN):
    try:
        value = (directory / name).read_text("utf-8", errors="replace").strip()
    except OSError:
        return default
    return value or default


def human_size(size):
    if size is None:
        return ""
    try:
        size = int(size)
    except (TypeError, ValueError):
        return ""
    if size <= 0:
        return ""
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{size} B"
        value /= 1024


def duration_text(seconds):
    try:
        seconds = max(0, int(seconds))
    except (TypeError, ValueError):
        return "Unknown"
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    return f"{minutes}m {secs}s"


def chipset(root, codename):
    registry = Path(os.environ.get("DEADZONE_DEVICE_REGISTRY", root / "bin/DeadZone-Devices"))
    keys = ("chipset", "soc", "platform", "cpu")
    profile_dir = registry / codename
    if not profile_dir.is_dir():
        return UNKNOWN
    for profile in sorted(profile_dir.glob("*.json")):
        try:
            data = json.loads(profile.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        stack = [data]
        while stack:
            item = stack.pop(0)
            if isinstance(item, dict):
                for key in keys:
                    value = item.get(key)
                    if isinstance(value, str) and value.strip():
                        return value.strip()
                stack.extend(item.values())
            elif isinstance(item, list):
                stack.extend(item)
    return UNKNOWN


def version(root):
    try:
        raw = (root / "Version").read_text("utf-8", errors="replace").strip()
    except OSError:
        return UNKNOWN
    raw = re.sub(r"^[Vv]+", "", raw)
    return f"V{raw}" if re.fullmatch(r"\d+(\.\d+)*", raw) else UNKNOWN


def header(root, builder):
    ddevice = root / "bin/ddevice"
    codename = read(ddevice, "device_f.txt")
    rom_code = read(ddevice, "base_rom_code.txt")
    hyperos = read(ddevice, "rom_os.txt")
    if hyperos != UNKNOWN and rom_code != UNKNOWN and not rom_code.startswith(hyperos):
        hyperos = f"{hyperos} {rom_code}"
    elif hyperos == UNKNOWN:
        hyperos = rom_code
    region = read(ddevice, "device_type.txt")
    if region != UNKNOWN and "Global" in region:
        region = f"Global ({region})"
    fields = [
        ("Device", read(ddevice, "name_devices.txt")),
        ("Codename", codename),
        ("HyperOS", hyperos),
        ("Android", read(ddevice, "androidver.txt")),
        ("SDK", read(ddevice, "sdkLevel.txt")),
        ("Region", region),
        ("Chipset", chipset(root, codename)),
        ("ROM Edition", os.environ.get("DEADZONE_ROM_EDITION", "GamingPlus")),
        ("Version", version(root)),
        ("Builder", builder or UNKNOWN),
    ]
    lines = [TAG + " GamingPlus ROM Builder", RULE]
    lines += [f"{TAG} {label:<13}: {value}" for label, value in fields]
    lines.append(RULE)
    return lines


def result(status, root, size, seconds, stage):
    lines = [RULE, TAG + " " + RESULTS.get(status, "BUILD " + status.upper())]
    human = human_size(size)
    if status == "success" and human:
        lines.append(f"{TAG} {'ROM Size':<13}: {human}")
    if status != "success":
        lines.append(f"{TAG} {'Stage':<13}: {stage or UNKNOWN}")
    if seconds is not None:
        lines.append(f"{TAG} {'Build Time':<13}: {duration_text(seconds)}")
    lines.append(RULE)
    return lines


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    head = sub.add_parser("header")
    head.add_argument("--root", default="toolbuild")
    head.add_argument("--builder", default="")
    res = sub.add_parser("result")
    res.add_argument("--status", required=True, choices=sorted(RESULTS))
    res.add_argument("--root", default="toolbuild")
    res.add_argument("--size", default="")
    res.add_argument("--duration", default="")
    res.add_argument("--stage", default="")
    args = parser.parse_args(argv)
    root = Path(args.root)
    if args.command == "header":
        lines = header(root, args.builder)
    else:
        lines = result(args.status, root, args.size, args.duration, args.stage)
    for line in lines:
        print(line)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("```\n" + "\n".join(lines) + "\n```\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
