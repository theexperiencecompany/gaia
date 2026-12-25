"""Catalog connectors that run a script against a provider's pinned SDK."""

from app.config.connector_catalog.aws import AWS_ACCESS_KEY
from app.config.connector_catalog.row import CatalogRow, actions, env_key

# The stripe package verifies TLS against its own bundle and ignores SSL_CERT_FILE; a runner
# that trusts another CA (the provider simulator) exports it there, and this keeps the bundle.
_STRIPE_CA_BUNDLE = "stripe.ca_bundle_path = os.environ.get('SSL_CERT_FILE', stripe.ca_bundle_path)"

SDK_CONNECTORS: list[CatalogRow] = [
    CatalogRow(
        id="openai-sdk",
        name="OpenAI Python SDK",
        spec={
            "kind": "sdk",
            "provider_domain": "openai.com",
            "capability": "Script your OpenAI account with the official Python SDK",
            "sdk_runtime": "python",
            "install": [{"manager": "pip", "name": "openai", "version": "3.60.0"}],
            "auth": [
                env_key("OPENAI_API_KEY", "OpenAI API key", "https://platform.openai.com/api-keys")
            ],
            "usage": {
                "guidance": (
                    "OpenAI() reads OPENAI_API_KEY itself. Use client.responses.create(model, "
                    "input), client.embeddings.create(model, input), client.files.list() and "
                    "client.batches.list(); print results with .model_dump_json()."
                )
            },
            "allowed_hosts": ["api.openai.com"],
            "actions": actions(
                ("Ask a model", "responses.create"),
                ("Create an image", "images.generate"),
                ("Turn speech into text", "audio.transcriptions.create"),
                ("Your files", "files.list"),
                ("AI models", "models.list"),
            ),
            "verify": {
                "args": [
                    "-c",
                    "from openai import OpenAI; print(OpenAI().get('/me', cast_to=str))",
                ],
                "identity": {"json_path": "email"},
            },
        },
    ),
    CatalogRow(
        id="stripe-sdk",
        name="Stripe Python SDK",
        spec={
            "kind": "sdk",
            "provider_domain": "stripe.com",
            "capability": "Script your Stripe account with the official Python SDK",
            "sdk_runtime": "python",
            "install": [{"manager": "pip", "name": "stripe", "version": "17.1.0"}],
            "auth": [
                env_key("STRIPE_API_KEY", "Secret key", "https://dashboard.stripe.com/apikeys")
            ],
            "usage": {
                "guidance": (
                    "The SDK does not read the env itself: start with stripe.api_key = "
                    "os.environ['STRIPE_API_KEY'] and " + _STRIPE_CA_BUNDLE + ". "
                    "Use stripe.Customer.list(limit=10), "
                    "stripe.Charge.list(), stripe.Subscription.list() and stripe.Balance.retrieve(); "
                    "print results with json.dumps(obj.to_dict())."
                )
            },
            "allowed_hosts": ["api.stripe.com", "files.stripe.com"],
            "actions": actions(
                ("Customers", "Customer.list"),
                ("Invoices", "Invoice.list"),
                ("Your balance", "Balance.retrieve"),
                ("Refund a payment", "Refund.create"),
                ("Reports across many records", "Charge.list"),
            ),
            "verify": {
                "args": [
                    "-c",
                    "import json, os, stripe; stripe.api_key = os.environ['STRIPE_API_KEY']; "
                    + _STRIPE_CA_BUNDLE
                    + "; print(json.dumps(stripe.Account.retrieve().to_dict()))",
                ],
                "identity": {"json_path": "settings.dashboard.display_name"},
            },
        },
    ),
    CatalogRow(
        id="boto3",
        name="AWS SDK for Python (boto3)",
        spec={
            "kind": "sdk",
            "provider_domain": "amazonaws.com",
            "capability": "Script your AWS account with boto3",
            "sdk_runtime": "python",
            "install": [{"manager": "pip", "name": "boto3", "version": "1.44.13"}],
            "auth": [AWS_ACCESS_KEY],
            "usage": {
                "guidance": (
                    "boto3 reads the access key from ~/.aws/credentials and the user's default "
                    "region from ~/.aws/config; pass region_name to boto3.client(...) for another. "
                    "Print results with json.dumps(response, default=str)."
                )
            },
            "allowed_hosts": ["*.amazonaws.com"],
            "actions": actions(
                ("Storage buckets and files", "s3.list_buckets"),
                ("Servers", "ec2.describe_instances"),
                ("Costs", "ce.get_cost_and_usage"),
                ("Copy files to storage", "s3.upload_file"),
                ("Work across many resources", "script"),
            ),
            "verify": {
                "args": [
                    "-c",
                    "import boto3, json; print(json.dumps(boto3.client('sts', "
                    "region_name='us-east-1').get_caller_identity(), default=str))",
                ],
                "identity": {"json_path": "Arn"},
            },
        },
    ),
    CatalogRow(
        id="resend-sdk",
        name="Resend Python SDK",
        spec={
            "kind": "sdk",
            "provider_domain": "resend.com",
            "capability": "Script email and domains with the Resend Python SDK",
            "sdk_runtime": "python",
            "install": [{"manager": "pip", "name": "resend", "version": "2.56.2"}],
            "auth": [env_key("RESEND_API_KEY", "Resend API key", "https://resend.com/api-keys")],
            "usage": {
                "guidance": (
                    "Start with resend.api_key = os.environ['RESEND_API_KEY']. Use "
                    "resend.Emails.send({from, to, subject, html}), resend.Domains.list(), "
                    "resend.Audiences.list() and resend.Contacts.list(audience_id=...); results "
                    "are dicts, so print them with json.dumps."
                )
            },
            "allowed_hosts": ["api.resend.com"],
            "actions": actions(
                ("Send an email", "Emails.send"),
                ("Send many emails at once", "Batch.send"),
                ("Audiences", "Audiences.list"),
                ("Contacts", "Contacts.list"),
                ("Domains", "Domains.list"),
            ),
            "verify": {
                "args": [
                    "-c",
                    "import json, os, resend; resend.api_key = os.environ['RESEND_API_KEY']; "
                    "print(json.dumps(resend.Domains.list()))",
                ],
                "identity": {"json_path": "data.0.name"},
            },
        },
    ),
]
