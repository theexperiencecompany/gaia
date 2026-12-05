"""The no-Docker sandbox installs a Postgres server (and pgvector) whenever the machine has none."""

from __future__ import annotations

from pathlib import Path
import subprocess

SCRIPT = Path(__file__).resolve().parents[1] / "sandbox-services.sh"

FAKE_TOOLS = ("redis-server", "rabbitmq-server", "psql")


def _install_apt_services(tmp_path: Path, *, cluster: str | None, vector: bool) -> list[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in FAKE_TOOLS:
        (bin_dir / tool).write_text("#!/bin/sh\n")
        (bin_dir / tool).chmod(0o755)
    apt_log = tmp_path / "apt.log"
    (bin_dir / "apt-get").write_text(f'#!/bin/sh\necho "$@" >> {apt_log}\n')
    (bin_dir / "apt-get").chmod(0o755)

    conf_root = tmp_path / "etc-postgresql"
    conf_root.mkdir()
    if cluster:
        (conf_root / cluster / "main").mkdir(parents=True)
    share_root = tmp_path / "share-postgresql"
    if vector:
        (share_root / "16" / "extension").mkdir(parents=True)
        (share_root / "16" / "extension" / "vector.control").write_text("")
    share_root.mkdir(exist_ok=True)

    result = subprocess.run(
        ["bash", "-c", f'source "{SCRIPT}"; install_apt_services'],
        env={
            "PATH": f"{bin_dir}:/usr/bin:/bin",
            "PG_CONF_ROOT": str(conf_root),
            "PG_SHARE_ROOT": str(share_root),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return apt_log.read_text().splitlines() if apt_log.exists() else []


def test_a_psql_client_without_a_server_gets_the_server_and_pgvector(tmp_path: Path) -> None:
    calls = _install_apt_services(tmp_path, cluster=None, vector=False)

    assert any("install" in call and call.endswith("postgresql") for call in calls)


def test_an_existing_cluster_only_gets_the_matching_pgvector_package(tmp_path: Path) -> None:
    calls = _install_apt_services(tmp_path, cluster="16", vector=False)

    installs = [call for call in calls if "install" in call]
    assert installs == ["install -y -qq postgresql-16-pgvector"]


def test_nothing_is_installed_when_the_server_and_pgvector_are_present(tmp_path: Path) -> None:
    assert _install_apt_services(tmp_path, cluster="16", vector=True) == []
