"""Build the gaia-connector E2B template: E2B's base image with every catalog connector's tools installed.

Run: mise connectors:template [--name gaia-connector]. The install is the connector runner's
own install script over every catalog package, so each package leaves the marker a call's
install looks for and skips: a catalog connector's call starts with nothing to download.
Templates are per E2B cluster, so build it once per cluster (E2B_DOMAIN), then set
E2B_CONNECTOR_TEMPLATE to the alias it prints. Not a CI lane.
"""

import argparse
import os
from pathlib import Path
import sys
import tempfile

from e2b import Template
from e2b.template.logger import LogEntry
from e2b.template.main import TemplateBuilder

from app.config.connector_catalog import CONNECTOR_CATALOG
from app.constants.connectors import CONNECTOR_INSTALL_SCRIPT_PATH
from app.models.connector_packages import (
    InstallPackage,
)
from app.services.connectors.install import install_script

_TEMPLATE_NAME = "gaia-connector"
_MEMORY_MB = 1024
_CPU_COUNT = 2
_SCRIPT_FILE = "install.sh"


def catalog_packages() -> list[InstallPackage]:
    """Every package a catalog connector installs, in catalog order."""
    return [p for i in CONNECTOR_CATALOG if i.connector_config for p in i.connector_config.install]


def template(context: Path) -> TemplateBuilder:
    """Return E2B's base image with the catalog install run as root, as a call's install runs.

    The script is uploaded as a file: the locked packages' script outgrows one RUN command.
    """
    (context / _SCRIPT_FILE).write_text(install_script(catalog_packages()))
    return (
        Template(file_context_path=context)
        .from_base_image()
        .copy(_SCRIPT_FILE, CONNECTOR_INSTALL_SCRIPT_PATH, user="root")
        .run_cmd(
            f"bash {CONNECTOR_INSTALL_SCRIPT_PATH} && rm -f {CONNECTOR_INSTALL_SCRIPT_PATH}",
            user="root",
        )
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default=_TEMPLATE_NAME, help="template alias")
    args = parser.parse_args()
    for required in ("E2B_API_KEY", "E2B_DOMAIN"):
        if not os.environ.get(required):
            print(f"{required} is not set; run it as `mise infisical connectors:template`")
            return 1
    print(f"building {args.name} on {os.environ['E2B_DOMAIN']}", file=sys.stderr)

    def on_log(entry: LogEntry) -> None:
        print(f"  [e2b] {entry}", file=sys.stderr)

    with tempfile.TemporaryDirectory() as context:
        info = Template.build(
            template(Path(context)),
            alias=args.name,
            memory_mb=_MEMORY_MB,
            cpu_count=_CPU_COUNT,
            on_build_logs=on_log,
        )
    print(f"built {info} on {os.environ['E2B_DOMAIN']}; set E2B_CONNECTOR_TEMPLATE={args.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
