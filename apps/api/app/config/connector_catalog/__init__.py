"""GAIA's first-party connectors: specs the agent never has to draft, run exactly like one it did.

Each entry is a platform integration whose connector_config is an ordinary ConnectorSpec,
so listing, connecting, running, approvals and scrubbing are the connector path itself.
"""

from app.config.app_logos import own_logo
from app.config.connector_catalog.cli import CLI_CONNECTORS
from app.config.connector_catalog.rest import DEVELOPER_APIS
from app.config.connector_catalog.rest_builders import BUILDER_APIS
from app.config.connector_catalog.rest_business import BUSINESS_APIS
from app.config.connector_catalog.rest_everyday import EVERYDAY_APIS
from app.config.connector_catalog.rest_work import WORK_APIS
from app.config.connector_catalog.row import CatalogRow
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import GOOGLE_FAVICON_DEFAULT_SIZE, GOOGLE_FAVICON_URL
from app.models.connector_models import (
    parse_connector_spec,
)
from app.models.connector_packages import (
    PackageManager,
)
from app.models.oauth_models import OAuthIntegration


def _entry(row: CatalogRow) -> OAuthIntegration:
    connector = parse_connector_spec(row.spec)
    if any(package.manager is PackageManager.SCRIPT for package in connector.install):
        raise ValueError(
            f"catalog connector {row.id!r} installs by script: pin a package GAIA can lock or checksum"
        )
    return OAuthIntegration(
        id=row.id,
        name=row.name,
        description=connector.capability,
        category=row.category,
        provider=row.id,
        managed_by=MANAGED_BY_CONNECTOR,
        connector_config=connector,
        icon_url=own_logo(row.id)
        or GOOGLE_FAVICON_URL.format(
            domain=connector.provider_domain, size=GOOGLE_FAVICON_DEFAULT_SIZE
        ),
    )


REST_APIS = (
    *DEVELOPER_APIS,
    *BUSINESS_APIS,
    *WORK_APIS,
    *BUILDER_APIS,
    *EVERYDAY_APIS,
)

CONNECTOR_CATALOG: tuple[OAuthIntegration, ...] = tuple(
    _entry(row)
    for row in (
        *CLI_CONNECTORS,
        *(api.row() for api in REST_APIS),
    )
)
