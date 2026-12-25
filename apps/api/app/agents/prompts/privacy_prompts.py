"""The privacy facts chat may state, read from docs/GAIA.md so the page stays their one owner.

They sit in the static prompt because the knowledge lookup is best effort, and a privacy
answer written without the facts is a guess.
"""

from app.constants.catalog import GAIA_KNOWLEDGE_PATH

PRIVACY_HEADING = "# Your Data & Privacy\n"

_PAGE = GAIA_KNOWLEDGE_PATH.read_text(encoding="utf-8")

PRIVACY_FACTS = (
    "## Privacy facts, in your own words from your public page\n\n"
    + _PAGE.split(PRIVACY_HEADING, 1)[1].split("\n# ", 1)[0].strip()
)
