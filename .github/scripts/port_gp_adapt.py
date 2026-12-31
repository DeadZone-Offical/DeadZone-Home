#!/usr/bin/env python3
"""Adapt a Port candidate tree after overlaying the GamingPlus engine.

Usage: port_gp_adapt.py <candidate_dir> <gp_sha>
Idempotent: every patch is anchored on the exact Port/GamingPlus text it
replaces and is a no-op when already applied.
"""
import pathlib
import sys

root = pathlib.Path(sys.argv[1])
gp_sha = sys.argv[2]

def patch(rel, old, new, required=True):
    p = root / rel
    t = p.read_text()
    if new in t:
        return
    if old not in t:
        if required:
            raise SystemExit(f"adapt anchor missing in {rel}:\n{old[:200]}")
        return
    p.write_text(t.replace(old, new, 1))
    print(f"patched {rel}")

# 1) Choice mapping + internal GamingPlus tools default, right after the
#    Port runtime sources are loaded (before any download/mod stage).
patch(
    "build.sh",
    'source "$work_dir/bin/port/guide_prepare.sh"\n',
    'source "$work_dir/bin/port/guide_prepare.sh"\n'
    "# GamingPlus engine (synced): map the independent Port choices once at\n"
    "# this boundary. Missing legacy inputs default to yes/yes; an explicit\n"
    "# submitted no is preserved. Mandatory Porting steps stay unconditional.\n"
    'source "$work_dir/bin/modfile/lib/gp_choices.sh"\n'
    'export DEADZONE_GP_SYSTEM_MODS="${DEADZONE_PORT_SYSTEM_MODS:-${DEADZONE_GP_SYSTEM_MODS:-yes}}"\n'
    'export DEADZONE_GP_MODDED_APPS="${DEADZONE_PORT_MODDED_APPS:-${DEADZONE_GP_MODDED_APPS:-yes}}"\n'
    "gp_choice_validate || exit 2\n"
    'export DEADZONE_GAMINGPLUS_TOOLS="${DEADZONE_GAMINGPLUS_TOOLS:-$work_dir}"\n',
)

# 2) Device banner once metadata is reliable (after runtime finalize).
_banner_new = (
    "finalize_runtime_state\n"
    "# Compact DEADZONE banner: Stock target and Port donor separately,\n"
    "# before any mod details. Missing files simply omit their line.\n"
    "for role_file in stock_device_f.txt stock_base_rom_code.txt port_device_f.txt port_base_rom_code.txt; do\n"
    '    [[ -s "$work_dir/bin/port/$role_file" ]] && printf \'[DEADZONE] %s: %s\\n\' "$role_file" "$(tr -d \'\\r\\n\' < "$work_dir/bin/port/$role_file")"\n'
    "done\n"
    'if [[ -f "$work_dir/bin/ddevice/device_banner.sh" ]]; then\n'
    '    bash "$work_dir/bin/ddevice/device_banner.sh" --root "$work_dir" --builder "${builder_name:-}" || warn "Device banner could not be completed"\n'
    "fi\n"
)
patch("build.sh", "finalize_runtime_state\n", _banner_new, required=False)

# 3) Post-merge mod pipeline: GP dispatchers own UpdateFile/MOD APP/Patches
#    and ADD (China), each choice-gated internally. Port's versioned
#    app_payloads dispatcher (China OS4/A17) stays first and independent.
patch(
    "build.sh",
    'bash "$work_dir/bin/modfile/app_payloads.sh" || warn "Versioned application payload dispatcher failed; continuing build"\n'
    'bash "$work_dir/bin/modfile/Universal/insfile.sh"\n'
    'bash "$work_dir/bin/modfile/UpdateFile/insupdate.sh"\n'
    'bash "$work_dir/bin/package/patchpackage.sh"\n',
    'if [[ -f "$work_dir/bin/modfile/app_payloads.sh" ]]; then\n'
    '    bash "$work_dir/bin/modfile/app_payloads.sh" || warn "Versioned application payload dispatcher failed; continuing build"\n'
    "fi\n"
    'bash "$work_dir/bin/modfile/Universal/insfile.sh" || exit 1\n'
    'bash "$work_dir/bin/modfile/insupdate.sh" || exit 1\n'
    'if [[ -f "$work_dir/bin/modfile/ADD/install.sh" ]]; then\n'
    '    bash "$work_dir/bin/modfile/ADD/install.sh" || exit 1\n'
    "fi\n"
    'bash "$work_dir/bin/package/patchpackage.sh" || exit $?\n',
)

# 4) Bounded retries for per-role downloads (output discovery already
#    handles Content-Disposition naming in download_role).
patch(
    "bin/port/prepare.sh",
    'aria2c --max-download-limit=1024M --file-allocation=none -s10 -x10 -j1 \\\n'
    '            --content-disposition=true --dir="$role_dir" "$input_rom"',
    'aria2c --max-download-limit=1024M --file-allocation=none -s10 -x10 -j1 \\\n'
    '            --max-tries=5 --retry-wait=10 --timeout=60 --connect-timeout=30 \\\n'
    '            --content-disposition=true --dir="$role_dir" "$input_rom"',
    required=False,
)

(root / "GP_SYNC_INFO.md").write_text(
    "# GamingPlus engine sync\n\n"
    f"- GamingPlus source SHA: `{gp_sha}`\n"
    "- Preserved Port contracts: `build.sh` two-ROM flow, `bin/port/*`, "
    "`bin/vintf_manager.py`, `bin/fix_identity.py`, `packROM.sh`, "
    "`bin/port/uploadROM.sh` packaging, `tests/`.\n"
    "- Choices: `DEADZONE_PORT_SYSTEM_MODS` / `DEADZONE_PORT_MODDED_APPS` "
    "map once in `build.sh` to the GamingPlus choice gates (`yes` default).\n"
    "- Re-run the Home `port-gp-sync` workflow with the same pinned SHAs to "
    "prove idempotence (no diff).\n"
)
print("adaptation complete")
