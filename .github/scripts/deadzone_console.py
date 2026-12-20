#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# DeadZone GamingPlus - workflow console filter
#
# The build already prints its own DEADZONE stage list (bin/logging.sh). This
# filter keeps the workflow console to that list plus the workflow's own
# status lines, while preserving:
#
#   * every [DEADZONE] stage / header / footer line,
#   * every warning ([WARNING], [BLOCKER], ::warning::) and failure
#     ([FAILED], [ERROR], ::error::, ERROR:, Traceback) - never filtered,
#   * the exact exit status and pipefail behaviour of the command it wraps.
#
# Everything else (per-file patch noise, tool verbosity, progress spam) is
# dropped from the console and kept in the log file the workflow tees.
#
# Usage: deadzone_console.py STAGE          (reads stdin)
#        deadzone_console.py passthrough    (prints every line unchanged)
# ---------------------------------------------------------------------------
import re
import sys

STAGE = "[DEADZONE]"

# Lines that must always survive, whatever their shape.
KEEP = re.compile(
    r"^\s*(?:"
    r"\[DEADZONE\]|"
    r"\[(?:WARNING|WARN|BLOCKER|ERROR|FAILED|FAIL)\]|"
    r"::(?:error|warning|notice)::|"
    r"ERROR:|FAILED:|FATAL:|Traceback|"
    r"Process completed with exit code"
    r")",
    re.I,
)

# Routine noise removed at normal verbosity.
NOISE = [
    re.compile(r"^\[PATCH\]"),
    re.compile(r"^\[MODFILE\]"),
    re.compile(r"^\[DeadZone(?:[^\]]*)\]"),
    re.compile(r"^\[Drive\]\s+(?:Transferred|Elapsed)"),
    re.compile(r"^\[PixelDrain\]\s+(?:Uploading|Transferred)"),
    re.compile(r"^\[\w+\]\s+\d+%"),                        # generic progress bars
    re.compile(r"^\s*\S+\s+\d+%\s+.*\b(?:ETA|eta)\b"),      # aria2c / curl progress
    re.compile(r"^\[#\w+\s+[\d.]+\s*[KMGT]?i?B/[\d.]+\s*[KMGT]?i?B\(\d+%\)"),
    re.compile(r"^\s*(?:adding|inflating|deflating|stored)\s"),
    re.compile(r"^\s*(?:ok|OK)\s*$"),
]


def listen(stream):
    for raw in stream:
        yield raw.rstrip("\r\n")


def main(argv):
    if len(argv) != 1:
        sys.stderr.write("Usage: deadzone_console.py STAGE|passthrough\n")
        return 2
    mode = argv[0]
    if mode == "passthrough":
        for line in listen(sys.stdin):
            print(line, flush=True)
        return 0
    for line in listen(sys.stdin):
        if KEEP.search(line):
            print(line, flush=True)
            continue
        if any(pattern.search(line) for pattern in NOISE):
            continue
        # Unclassified output is hidden: the detailed log keeps it.
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
