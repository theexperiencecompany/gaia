"""The AWS access key as the AWS CLI and boto3 both read it: one method, for both catalog connectors."""

from typing import Any

AWS_ACCESS_KEY: dict[str, Any] = {
    "kind": "key",
    "fields": [
        {"name": "access_key_id", "label": "Access key ID", "placeholder": "AKIA..."},
        {"name": "secret_access_key", "label": "Secret access key"},
        {"name": "region", "label": "Default region", "input": "text", "placeholder": "us-east-1"},
    ],
    "files": [
        {
            "path": "~/.aws/credentials",
            "template": (
                "[default]\n"
                "aws_access_key_id = {access_key_id}\n"
                "aws_secret_access_key = {secret_access_key}\n"
            ),
        },
        {"path": "~/.aws/config", "template": "[default]\nregion = {region}\n"},
    ],
    "token_url": "https://console.aws.amazon.com/iam/home#/security_credentials",  # nosec B105 -- a page URL, not a key
}
