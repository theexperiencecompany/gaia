"""Run the alembic CLI under the test suite's hermetic settings, for the database gates.

The gates (mise db:check, db:lint) need only the database URL, but env.py imports the
app's settings, which refuse to load without every secret a deployment requires. The
suite's offline environment provides fake ones, so a new required secret cannot break
the gates. Usage (from apps/api): uv run python scripts/alembic_offline.py <alembic args>
"""

from pathlib import Path
import sys

API_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(API_ROOT))

from alembic.config import main
import tests.offline_env  # noqa: F401 -- must run before any app import

if __name__ == "__main__":
    main(argv=sys.argv[1:], prog="alembic")
