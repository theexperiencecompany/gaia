"""Composio's category names are filed under GAIA's own."""

import pytest

from app.constants.integrations import IntegrationCategory
from app.models.composio_toolkit_models import ToolkitRecord
from app.schemas.integrations.composio_setup import ComposioToolkit
from app.services.composio.instance_toolkits import build_toolkit_integration
from app.services.composio.toolkit_catalog import primary_category


def _toolkit(*categories: str) -> ComposioToolkit:
    return ComposioToolkit(
        slug="x",
        name="X",
        description="",
        logo=None,
        categories=list(categories),
        auth_schemes=["OAUTH2"],
        composio_managed=True,
        no_auth=False,
        tools_count=1,
        triggers_count=0,
    )


@pytest.mark.parametrize(
    ("name", "category"),
    [
        ("email", IntegrationCategory.EMAIL_CALENDAR),
        ("scheduling & booking", IntegrationCategory.EMAIL_CALENDAR),
        ("team chat", IntegrationCategory.COMMUNICATION),
        ("project management", IntegrationCategory.TASKS),
        ("file management & storage", IntegrationCategory.FILES_NOTES),
        ("social media marketing", IntegrationCategory.SOCIAL),
        ("crm", IntegrationCategory.SALES),
        ("drip emails", IntegrationCategory.MARKETING),
        ("customer support", IntegrationCategory.SUPPORT),
        ("accounting", IntegrationCategory.FINANCE),
        ("images & design", IntegrationCategory.DESIGN),
        ("model context protocol", IntegrationCategory.DEVELOPER),
        ("business intelligence", IntegrationCategory.ANALYTICS),
        ("ai agents", IntegrationCategory.AI_ML),
        ("online courses", IntegrationCategory.EDUCATION),
        ("news & lifestyle", IntegrationCategory.NEWS),
        ("places & weather", IntegrationCategory.PLACES),
        ("fitness", IntegrationCategory.HEALTH),
        ("human resources", IntegrationCategory.HR),
        ("legal & public records", IntegrationCategory.LEGAL),
        ("Developer Tools", IntegrationCategory.DEVELOPER),
    ],
)
def test_a_composio_category_is_filed_under_gaias(name: str, category: IntegrationCategory) -> None:
    assert primary_category(_toolkit(name)) == category


@pytest.mark.parametrize("categories", [(), ("something new",)])
def test_an_unknown_or_missing_category_is_other(categories: tuple[str, ...]) -> None:
    assert primary_category(_toolkit(*categories)) == IntegrationCategory.OTHER


def test_the_first_category_gaia_knows_wins() -> None:
    assert primary_category(_toolkit("something new", "crm", "email")) == IntegrationCategory.SALES


@pytest.mark.parametrize(
    ("stored", "listed"),
    [
        ("crm", IntegrationCategory.SALES),
        ("Notes", IntegrationCategory.FILES_NOTES),
        ("sales", "sales"),
    ],
)
def test_a_toolkit_added_under_composios_name_is_listed_under_gaias(
    stored: str, listed: str
) -> None:
    record = ToolkitRecord(
        slug="acme",
        name="Acme",
        description="Acme.",
        logo=None,
        category=stored,
        auth_scheme="OAUTH2",
    )

    assert build_toolkit_integration(record, origin="user").category == listed
