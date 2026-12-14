#!/usr/bin/env python3
"""Install / uninstall the NotifyHub plugin for Muse Code.

Muse Code loads plugin bundles through its own store, so this installer
shells out to the `muse` binary (found via $MUSE_BIN, then PATH, then
~/.local/bin/muse — check with `which muse`):

  python3 install.py             # install (or update) + approve hook capabilities
  python3 install.py --dry-run   # show the commands, change nothing
  python3 install.py --remove    # remove the plugin from the Muse store

The bundle in this directory uses the Claude-compatible layout
(.claude-plugin/plugin.json + hooks/hooks.json) that Muse imports; the hook
script it registers is notifyhub-muse.py, which spawns notifyhub-push.py
(the NotifyHub CLI) — the same push path the OpenCode plugin uses. Install
the CLI once via `make install-plugin` (OpenCode target) or set
NOTIFYHUB_PUSH_SCRIPT.

Approval: Muse gates third-party plugin hooks behind per-capability review.
`muse plugins install` registers them as review_needed; this installer then
runs `muse plugins approve notifyhub`, which trusts every hook capability in
the bundle. Re-running the installer after editing the bundle updates the
cached copy (`muse plugins update`) and re-approves, because a changed hook
definition is a new capability revision.
"""

import argparse
import os
import shutil
import subprocess
import sys

PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ID = "notifyhub"


def find_muse() -> str:
    """Locate the muse binary: $MUSE_BIN, then PATH, then ~/.local/bin/muse."""
    env_bin = os.environ.get("MUSE_BIN")
    if env_bin:
        return env_bin
    on_path = shutil.which("muse")
    if on_path:
        return on_path
    local = os.path.expanduser(os.path.join("~", ".local", "bin", "muse"))
    return local if os.path.exists(local) else ""


def run(muse: str, *args: str) -> bool:
    print(f"+ {' '.join([muse, *args])}")
    result = subprocess.run([muse, *args])
    return result.returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the commands, change nothing")
    parser.add_argument("--remove", action="store_true", help="uninstall the NotifyHub plugin")
    args = parser.parse_args()

    muse = find_muse()
    if not muse:
        print(
            "✗ `muse` binary not found (checked $MUSE_BIN, PATH, ~/.local/bin/muse). "
            "Run `which muse` to locate it, or set MUSE_BIN.",
            file=sys.stderr,
        )
        return 1

    if args.remove:
        commands = [("plugins", "remove", PLUGIN_ID)]
    elif args.dry_run:
        commands = [
            ("plugins", "validate", PLUGIN_DIR),
            ("plugins", "install", PLUGIN_DIR, "--scope", "user"),
            ("plugins", "approve", PLUGIN_ID),
        ]
    else:
        commands = []

    if args.dry_run and not args.remove:
        for cmd in commands:
            print(f"+ {' '.join([muse, *cmd])}")
        print("  (re-running install.py updates an existing install and re-approves)")
        return 0

    if args.remove:
        ok = run(muse, *commands[0])
        print("✓ NotifyHub plugin removed from Muse" if ok else "✗ muse plugins remove failed")
        return 0 if ok else 1

    # Validate first so a malformed bundle fails before touching the store.
    if not run(muse, "plugins", "validate", PLUGIN_DIR):
        print("✗ plugin bundle validation failed; fix the bundle, then retry", file=sys.stderr)
        return 1

    if not run(muse, "plugins", "install", PLUGIN_DIR, "--scope", "user"):
        # Already installed: refresh the cached copy from this directory.
        if not run(muse, "plugins", "update", PLUGIN_ID):
            print("✗ muse plugins install/update failed", file=sys.stderr)
            return 1

    # Trust every hook capability in the bundle (review_needed until approved).
    if not run(muse, "plugins", "approve", PLUGIN_ID):
        print("✗ muse plugins approve failed", file=sys.stderr)
        return 1

    print("✓ NotifyHub plugin installed in Muse (scope: user)")
    print("  New Muse sessions pick it up automatically; restart running sessions.")
    if not os.access(os.path.join(PLUGIN_DIR, "notifyhub-muse.py"), os.X_OK):
        print("  Note: notifyhub-muse.py is not executable; run: chmod +x notifyhub-muse.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
