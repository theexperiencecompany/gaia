#!/usr/bin/env python3
"""Build (or rebuild) the `gaia-coder` E2B template.

Bakes `fuse3`, `juicefs`, and the mount script into a custom Python sandbox so
cold-start cost is dominated by E2B's microVM boot, not package install. Each
build produces a versioned template; the alias `gaia-coder` always points at
the latest.

Usage:
    cd apps/api
    uv run python scripts/build_e2b_template.py [--name gaia-coder] [--memory-mb 1024] [--cpu-count 2]

Requires `E2B_API_KEY` and `E2B_DOMAIN` in the env (we run on E2B's EU cluster:
`E2B_DOMAIN=e2b-juliett.dev`). Templates are per-cluster — one built on
`e2b.app` does not exist on the EU cluster and vice versa — so the domain is
required rather than defaulted, and must match the API's. Prints the resulting
template ID — set it as `E2B_TEMPLATE_ID` in Infisical (and the gaia-backend
container will pick it up on next boot).

Security posture
----------------
The default E2B Python image ships its sandbox user as a member of `sudo` with
NOPASSWD ALL — convenient for ad-hoc package installs, but catastrophic for
multi-tenant isolation: the JuiceFS daemon runs as root and (regardless of how
carefully we deliver creds) holds the meta-DB password somewhere in its
process tree. With unrestricted sudo, a malicious agent could `sudo cat
/proc/<juicefs_pid>/environ` and recover those creds — then re-mount the
cross-user namespace without `--subdir`. The fix is to remove the sandbox user
from the `sudo` group entirely.

The API drives root-needing operations (running mount.sh, tailing the JuiceFS
access log) via `sbx.commands.run(..., user="root")`, which e2b's envd honors
directly — no sudo involved. The agent's bash tool runs commands as the
unprivileged sandbox user; it has no path to root.
"""

from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import sys
import tarfile
from typing import cast

from dotenv import load_dotenv
from e2b import Template

# Make `app.*` importable when run directly as `python scripts/build_e2b_template.py`
# (sys.path[0] is the scripts/ dir, not the backend root). Matches the pattern
# used by the other apps/api/scripts.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agents.workspace.system_files import system_files
from app.config.secrets import inject_infisical_secrets
from app.constants.browser_sandbox import SANDBOX_BROWSER_INSTALL_COMMAND

JUICEFS_VERSION = "1.3.0"
JUICEFS_TARBALL = (
    f"https://github.com/juicedata/juicefs/releases/download/v{JUICEFS_VERSION}/"
    f"juicefs-{JUICEFS_VERSION}-linux-amd64.tar.gz"
)
TEMPLATE_NAME_DEFAULT = "gaia-coder"
# E2B's own build defaults. Coding-agent CLIs (OpenCode ~500MB resident) plus the
# JuiceFS daemons do not fit in 1GB: OpenCode was OOM-killed on a real run.
MEMORY_MB_DEFAULT = 1024
CPU_COUNT_DEFAULT = 2

MOUNT_SCRIPT_PATH = Path(__file__).parent / "mount_juicefs.sh"
JFS_LAUNCHER_PATH = Path(__file__).parent / "jfs_launcher.py"

# Release-pinned system files (docs, builtin skills), identical for every user: baked, not
# JuiceFS-mounted. mount_juicefs.sh bind-mounts this dir read-only at /workspace/.system.
SYSTEM_BAKE_DEST = "/etc/gaia/system"
# Staged under file_context so `.copy()` can pick it up; removed after the build.
SYSTEM_STAGING_TARBALL = MOUNT_SCRIPT_PATH.parent / "_gaia_system.tar.gz"


def _stage_system_tarball() -> None:
    """Write the shared _system files to a tarball for baking into the image.

    mtime is pinned to 0 so the artifact is reproducible and doesn't bust E2B's
    build cache when the file bodies are unchanged.
    """
    with tarfile.open(SYSTEM_STAGING_TARBALL, "w:gz") as tar:
        for f in system_files():
            data = f.body.encode("utf-8")
            info = tarfile.TarInfo(name=f.rel_path)
            info.size = len(data)
            info.mode = 0o644
            info.mtime = 0
            tar.addfile(info, io.BytesIO(data))


def build(name: str, memory_mb: int = MEMORY_MB_DEFAULT, cpu_count: int = CPU_COUNT_DEFAULT) -> str:
    # .env first, then Infisical (E2B_API_KEY lives there); local env wins.
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    inject_infisical_secrets()
    if not os.environ.get("E2B_API_KEY"):
        raise SystemExit("E2B_API_KEY is not set (checked Infisical and .env)")
    domain = os.environ.get("E2B_DOMAIN")
    if not domain:
        raise SystemExit("E2B_DOMAIN is not set (checked Infisical and .env)")
    if not MOUNT_SCRIPT_PATH.exists():
        raise SystemExit(f"Mount script not found at {MOUNT_SCRIPT_PATH}")
    if not JFS_LAUNCHER_PATH.exists():
        raise SystemExit(f"jfs_launcher not found at {JFS_LAUNCHER_PATH}")

    # Stage the baked system files into file_context (removed after the build).
    _stage_system_tarball()

    # All system-level work must run as root: apt_install does (auto), but
    # run_cmd / copy default to the image's user (non-root for python:3.11).
    builder = (
        Template(file_context_path=str(MOUNT_SCRIPT_PATH.parent))
        .from_python_image("3.11")
        .apt_install(
            [
                # Mount + storage primitives (required for JuiceFS to boot).
                "fuse3",
                "ca-certificates",
                "postgresql-client",
                "curl",
                "tar",
                # The user has no sudo, so Debian packages are baked here; add one when
                # telemetry shows demand (pip --user, npm, cargo still work without root).
                "git",
                "jq",
                "ripgrep",
                "fd-find",
                "build-essential",
                "pkg-config",
                "libpq-dev",
                "libssl-dev",
                "libffi-dev",
                "sqlite3",
                "tree",
                "less",
                "vim-tiny",
                "ffmpeg",
                "imagemagick",
                "graphviz",
            ]
        )
        # Common Python data, web, image, and document libraries baked into system Python
        # so agent scripts run immediately without burning turns on runtime `pip install`.
        .run_cmd(
            "pip install --no-cache-dir "
            "requests httpx beautifulsoup4 lxml pillow openpyxl pandas pypdf",
            user="root",
        )
        # No user_allow_other in /etc/fuse.conf: the API mounts JuiceFS as root, and leaving it
        # off closes a sudo-free re-mount path.
        .run_cmd(f"curl -fsSL {JUICEFS_TARBALL} -o /tmp/juicefs.tar.gz", user="root")
        .run_cmd("tar -xzf /tmp/juicefs.tar.gz -C /tmp", user="root")
        .run_cmd("install -m 0755 /tmp/juicefs /usr/local/bin/juicefs", user="root")
        .run_cmd(
            "rm -rf /tmp/juicefs.tar.gz /tmp/juicefs /tmp/LICENSE /tmp/README.md",
            user="root",
        )
        # Strip the user from every privilege group and purge sudo itself: no setuid binary is
        # left; the API uses commands.run(user="root") where root is needed.
        .run_cmd(
            "set -e; "
            "if id -u user >/dev/null 2>&1; then "
            "  gpasswd -d user sudo 2>/dev/null || true; "
            "  gpasswd -d user wheel 2>/dev/null || true; "
            "fi; "
            "rm -f /etc/sudoers.d/*-user /etc/sudoers.d/90-cloud-init-users "
            "       /etc/sudoers.d/nopasswd-user /etc/sudoers.d/user; "
            "if [ -f /etc/sudoers ]; then "
            "  sed -i '/^%sudo[[:space:]].*NOPASSWD/d' /etc/sudoers; "
            "  sed -i '/^user[[:space:]].*NOPASSWD/d' /etc/sudoers; "
            "fi; "
            # Purge sudo entirely. `--allow-remove-essential` is not needed
            # — sudo is not Essential. Run after the group-strip so we don't
            # leave a sudoers.d entry pointing at a now-removed binary.
            "DEBIAN_FRONTEND=noninteractive apt-get purge -y sudo 2>&1 | tail -3; "
            "apt-get autoremove -y --purge 2>&1 | tail -3; "
            "rm -rf /var/lib/apt/lists/*",
            user="root",
        )
        # Cache + workspace dirs. /workspace and /mnt/jfs are mode 0750 owned
        # by `user` so unprivileged ops work but no cross-uid leak is possible.
        .run_cmd(
            "mkdir -p /var/cache/juicefs /workspace /mnt/jfs && "
            "chown -R user:user /workspace /mnt/jfs && "
            "chmod 0750 /workspace /mnt/jfs && "
            "chmod 0755 /var/cache/juicefs",
            user="root",
        )
        # Staged in /tmp (E2B's copy cannot write /etc), moved as root: mount.sh 0750, root-only.
        # NOSONAR S5443: fixed /tmp paths, moved at once, never read back. verify_sandbox_hardening.sh
        # is not baked: it is pushed, run and deleted on demand.
        .copy("mount_juicefs.sh", "/tmp/mount.sh", mode=0o755)  # NOSONAR python:S5443
        .copy("jfs_launcher.py", "/tmp/jfs_launcher.py", mode=0o755)  # NOSONAR python:S5443
        .run_cmd(
            "mkdir -p /etc/gaia && "
            "mv /tmp/mount.sh /etc/gaia/mount.sh && "
            "mv /tmp/jfs_launcher.py /etc/gaia/jfs_launcher.py && "
            "chown root:root /etc/gaia /etc/gaia/mount.sh "
            "   /etc/gaia/jfs_launcher.py && "
            "chmod 0755 /etc/gaia && "
            "chmod 0750 /etc/gaia/mount.sh && "
            # 0755, not setuid: run by the user, juicefs could not mount without root anyway.
            "chmod 0755 /etc/gaia/jfs_launcher.py",
            user="root",
        )
        # browser-use for the browser runner (scripts/sandbox_browser): the same install the API
        # runs on first use in a sandbox made before it, so both land in one venv.
        .run_cmd(SANDBOX_BROWSER_INSTALL_COMMAND, user="user")
        # The system files SYSTEM_BAKE_DEST names. NOSONAR S5443: a fixed /tmp path extracted into
        # root-owned /etc/gaia/system in the next step, never read back.
        .copy(SYSTEM_STAGING_TARBALL.name, "/tmp/gaia_system.tar.gz")  # NOSONAR python:S5443
        .run_cmd(
            f"mkdir -p {SYSTEM_BAKE_DEST} && "
            f"tar -xzf /tmp/gaia_system.tar.gz -C {SYSTEM_BAKE_DEST} && "
            "rm -f /tmp/gaia_system.tar.gz && "
            f"chown -R root:root {SYSTEM_BAKE_DEST} && "
            f"find {SYSTEM_BAKE_DEST} -type d -exec chmod 0755 {{}} + && "
            f"find {SYSTEM_BAKE_DEST} -type f -exec chmod 0644 {{}} +",
            user="root",
        )
        # hidepid=invisible: the user cannot list or read other users' processes (the juicefs
        # daemon's included). Kept in /etc/fstab for every boot, and remounted now.
        .run_cmd(
            "set -e; "
            "grep -qE '^proc[[:space:]]+/proc' /etc/fstab 2>/dev/null && "
            "  sed -i -E 's|^(proc[[:space:]]+/proc[[:space:]]+proc[[:space:]]+)([^[:space:]]+)|\\1\\2,hidepid=invisible|' /etc/fstab || "
            "  echo 'proc /proc proc defaults,hidepid=invisible 0 0' >> /etc/fstab; "
            "mount -o remount,hidepid=invisible /proc 2>/dev/null || true",
            user="root",
        )
    )

    print(
        f"Building E2B template '{name}' on {domain} ({memory_mb}MB, {cpu_count} CPU)...",
        file=sys.stderr,
    )

    def _on_log(entry: object) -> None:
        # E2B streams build logs; surface them so the user can see progress
        print(f"  [e2b build] {entry}", file=sys.stderr)

    try:
        info = Template.build(
            builder,
            alias=name,
            memory_mb=memory_mb,
            cpu_count=cpu_count,
            on_build_logs=_on_log,
        )
    finally:
        SYSTEM_STAGING_TARBALL.unlink(missing_ok=True)
    template_id = (
        getattr(info, "template_id", None)
        or getattr(info, "id", None)
        or getattr(info, "templateID", None)
    )
    if not template_id:
        raise SystemExit(f"Build did not return a template id (got: {info!r})")
    print(template_id)
    return cast("str", template_id)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--name",
        default=TEMPLATE_NAME_DEFAULT,
        help="Template alias (default: gaia-coder)",
    )
    parser.add_argument(
        "--memory-mb",
        type=int,
        default=MEMORY_MB_DEFAULT,
        help=f"Sandbox memory in MB (default: {MEMORY_MB_DEFAULT})",
    )
    parser.add_argument(
        "--cpu-count",
        type=int,
        default=CPU_COUNT_DEFAULT,
        help=f"Sandbox vCPUs (default: {CPU_COUNT_DEFAULT})",
    )
    args = parser.parse_args()
    build(args.name, memory_mb=args.memory_mb, cpu_count=args.cpu_count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
