"""An app whose outside logo is no good shows GAIA's own picture of it."""

from app.config.app_logos import own_logo
from app.config.mcp_directory import MCP_DIRECTORY_SERVERS
from app.config.oauth_config import known_integrations
from tests.helpers import REPO_ROOT

PICTURES = REPO_ROOT / "apps/web/public/images/apps"
LISTED = REPO_ROOT / "apps/api/app/config/own_logos.txt"


def test_every_own_logo_has_its_picture_and_every_picture_is_used() -> None:
    assert sorted(LISTED.read_text().split()) == sorted(p.stem for p in PICTURES.glob("*.webp"))


def test_only_an_app_with_an_own_logo_leaves_its_outside_one() -> None:
    icons = {i.id: i.icon_url for i in known_integrations()}
    ids = [entry.server.id for entry in MCP_DIRECTORY_SERVERS]

    assert icons["alfredcamera-mcp"] == "/images/apps/alfredcamera-mcp.webp"
    assert any(
        (icons[i] or "").startswith("https://www.google.com/") for i in ids if not own_logo(i)
    )
