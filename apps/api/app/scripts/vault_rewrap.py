#!/usr/bin/env python3
"""Re-wrap every user's data key under the current KEK, after a KEK rotation or a move to the KMS.

Sealed values are never touched: only each data key's wrap changes, so this is quick and safe
to stop and start. Each old wrap is opened by the KEK that made it (an env ring id still in
CREDENTIAL_ENCRYPTION_KEYS, or the Infisical KMS key it names). Idempotent: a key already wrapped by
the current KEK is skipped unopened. Dry run unless --apply; it prints counts, never keys.

Usage::

    cd apps/api
    uv run python -m app.scripts.vault_rewrap            # how many would move
    uv run python -m app.scripts.vault_rewrap --apply
"""

from __future__ import annotations

import argparse
import asyncio

from app.services.envelope.data_keys import rewrap_all
from app.services.envelope.kek import current_kek


async def _run(apply: bool) -> None:
    target = current_kek()
    moved = await rewrap_all(target, apply=apply)
    verb = "re-wrapped" if apply else "would re-wrap"
    print(f"{verb} {moved} data key(s) under the {target.name} KEK, key {target.key_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--apply", action="store_true", help="write the new wraps")
    asyncio.run(_run(parser.parse_args().apply))


if __name__ == "__main__":
    main()
