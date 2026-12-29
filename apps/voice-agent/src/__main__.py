"""Voice agent CLI entrypoint."""

import sys


def main() -> None:
    """Run the voice worker for the one command, start.

    The worker is imported only then (the sanctioned inline-import exception for this CLI
    dispatcher); its errors propagate so failures surface with a full traceback.
    """
    if sys.argv[1:2] != ["start"]:
        print("Usage: python -m src start")  # noqa: T201 -- framework contract
        sys.exit(1)

    from src.agent import (  # noqa: PLC0415 -- heavy livekit agent module loads only when this command runs
        start_worker,
    )

    start_worker()


if __name__ == "__main__":
    main()
