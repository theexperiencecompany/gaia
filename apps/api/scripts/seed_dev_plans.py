#!/usr/bin/env python3
"""Seed the dev subscription_plans catalogue from the Dodo test products.

Reads the real Pro product prices from Dodo test mode through the installed SDK,
then writes one active Pro row per billing cycle with fixed ids and the real
product ids. Idempotent: a re-run updates the rows it owns and never inserts a
second Pro row for the same cycle.

Needs DODO_PAYMENTS_API_KEY and DODO_BASE_URL (or DODO_PAYMENTS_BASE_URL) in the
environment; never prints the key.

    uv run --frozen --no-sync python scripts/seed_dev_plans.py
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from typing import Any

from bson import ObjectId
from dodopayments import DodoPayments
from dodopayments.types.price import RecurringPrice
from pymongo import MongoClient
from pymongo.collection import Collection
from pymongo.database import Database
import redis

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.models.payment_models import PlanDuration, PlanTier
from scripts.plan_catalogue import (
    ADVERTISED_PRO_MONTHLY_PRICE,
    ProductPrice,
    build_plan_catalogue,
)

DODO_PRODUCT_IDS: dict[PlanDuration, str] = {
    PlanDuration.MONTHLY: "pdt_0Nh7pGqJN6NkghMXnbHZC",
    PlanDuration.YEARLY: "pdt_0Nh7pGuvf37vbW13hwinI",
}
DODO_INTERVAL: dict[PlanDuration, str] = {
    PlanDuration.MONTHLY: "Month",
    PlanDuration.YEARLY: "Year",
}

# Stable ids: a re-run finds the same rows even if the name-based fallback is
# what matched them first.
FIXED_IDS = {
    PlanDuration.MONTHLY: ObjectId("6d0d000000000000000000a1"),
    PlanDuration.YEARLY: ObjectId("6d0d000000000000000000a2"),
}

PLAN_CACHE_KEYS = ("plans:active", "plans:all")
TIMESTAMP_FIELDS = {"created_at", "updated_at"}


def mongo_uri() -> str:
    if uri := os.environ.get("MONGO_DB"):
        return uri
    name = os.environ.get("MONGO_DB_NAME", "GAIA")
    return f"mongodb://localhost:27017/{name}"


def default_database(client: MongoClient[dict[str, Any]]) -> Database[dict[str, Any]]:
    """The database the API reads: the URI's path, never a hardcoded GAIA.

    A linked worktree's MONGO_DB names its own database; writing to GAIA there
    would seed a catalogue the API never sees.
    """
    try:
        return client.get_default_database()
    except Exception:
        return client[os.environ.get("MONGO_DB_NAME", "GAIA")]


def dodo_client() -> DodoPayments:
    key = os.environ.get("DODO_PAYMENTS_API_KEY")
    if not key:
        raise SystemExit("DODO_PAYMENTS_API_KEY is not set (run through `mise infisical`)")
    base_url = os.environ.get("DODO_PAYMENTS_BASE_URL") or os.environ.get("DODO_BASE_URL")
    if base_url:
        return DodoPayments(bearer_token=key, base_url=base_url)
    return DodoPayments(bearer_token=key, environment="test_mode")


def fetch_price(client: DodoPayments, duration: PlanDuration) -> ProductPrice:
    product_id = DODO_PRODUCT_IDS[duration]
    product = client.products.retrieve(product_id)
    price = product.price
    if not isinstance(price, RecurringPrice):
        raise SystemExit(f"Dodo product {product_id} is not a subscription ({price.type})")
    if (
        price.payment_frequency_interval != DODO_INTERVAL[duration]
        or price.payment_frequency_count != 1
    ):
        raise SystemExit(
            f"Dodo product {product_id} bills every "
            f"{price.payment_frequency_count} {price.payment_frequency_interval}, "
            f"not the {duration} plan's 1 {DODO_INTERVAL[duration]}"
        )
    return ProductPrice(product_id=product_id, amount=price.price, currency=price.currency)


def require_advertised_monthly_price(monthly: ProductPrice) -> None:
    advertised = json.loads(ADVERTISED_PRO_MONTHLY_PRICE.read_text())
    if (monthly.amount, monthly.currency) != (advertised["amount"], advertised["currency"]):
        raise SystemExit(
            f"Dodo prices Pro monthly at {monthly.amount} {monthly.currency}, "
            f"but the marketing pages advertise {advertised['amount']} {advertised['currency']}"
        )


def desired_rows(monthly: ProductPrice, yearly: ProductPrice) -> list[dict[str, Any]]:
    rows = []
    for plan in build_plan_catalogue(monthly, yearly):
        if plan.plan_type is not PlanTier.PRO:
            continue
        row = plan.model_dump(exclude={"id"})
        row["_id"] = FIXED_IDS[plan.duration]
        rows.append(row)
    return rows


def catalogue_fields(row: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in {"_id", *TIMESTAMP_FIELDS}}


def reconcile(collection: Collection[dict[str, Any]], row: dict[str, Any]) -> str:
    existing = collection.find_one({"_id": row["_id"]})
    if existing is None:
        existing = collection.find_one({"name": row["name"], "duration": row["duration"]})

    now = row["updated_at"]
    if existing is None:
        collection.insert_one(row)
        return "created"

    row["_id"] = existing["_id"]
    changes = {
        key: (existing.get(key), value)
        for key, value in catalogue_fields(row).items()
        if existing.get(key) != value
    }
    if not changes:
        return "unchanged"

    collection.update_one(
        {"_id": existing["_id"]}, {"$set": {**catalogue_fields(row), "updated_at": now}}
    )
    return "updated"


def main() -> None:
    client = dodo_client()
    monthly = fetch_price(client, PlanDuration.MONTHLY)
    yearly = fetch_price(client, PlanDuration.YEARLY)
    require_advertised_monthly_price(monthly)

    rows = desired_rows(monthly, yearly)
    mongo: MongoClient[dict[str, Any]] = MongoClient(mongo_uri())
    try:
        collection = default_database(mongo)["subscription_plans"]
        outcomes = {row["duration"].value: reconcile(collection, row) for row in rows}

        cache = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
        cache.delete(*PLAN_CACHE_KEYS)

        written = [
            {
                "id": str(row["_id"]),
                "name": row["name"],
                "duration": row["duration"].value,
                "amount": row["amount"],
                "currency": row["currency"],
                "dodo_product_id": row["dodo_product_id"],
                "plan_type": row["plan_type"].value,
                "is_active": row["is_active"],
                "outcome": outcomes[row["duration"].value],
            }
            for row in rows
        ]
        for item in written:
            print(
                f"{item['outcome']:9} {item['name']} {item['duration']} "
                f"{item['amount']} {item['currency']} "
                f"({item['dodo_product_id']}, id {item['id']})"
            )
        print(json.dumps({"plans": written}, default=str))
    finally:
        mongo.close()


if __name__ == "__main__":
    main()
