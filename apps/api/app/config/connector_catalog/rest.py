"""Catalog connectors for developers' providers, each its REST API behind GAIA's host-locked request helper.

None of these providers has a CLI login GAIA can run or an OAuth app GAIA holds, so each is a key.
"""

from app.config.connector_catalog.row import RestApi, bearer_key
from app.models.connector_auth import AuthKind, BasicAuth, CredentialField, FieldInput, KeyAuth

DEVELOPER_APIS: list[RestApi] = [
    RestApi(
        id="resend",
        name="Resend",
        domain="resend.com",
        capability="Send email and manage domains, audiences and contacts with Resend",
        base_url="https://api.resend.com",
        auth=bearer_key("Resend API key", "https://resend.com/api-keys"),
        verify="/domains",
        identity="data.0.name",
        guidance=(
            "Endpoints: GET /domains, GET /audiences, POST /audiences {name}, "
            "DELETE /audiences/{id}, GET /audiences/{id}/contacts, POST /emails "
            "{from, to, subject, html}. A sending-only key answers 401 "
            "restricted_api_key to anything but POST /emails."
        ),
    ),
    RestApi(
        id="openai-api",
        name="OpenAI API",
        domain="openai.com",
        capability="Run OpenAI models and manage your files, batches and vector stores",
        base_url="https://api.openai.com/v1",
        auth=bearer_key("OpenAI API key", "https://platform.openai.com/api-keys"),
        verify="/me",
        identity="email",
        guidance=(
            "Endpoints: GET /models, POST /responses {model, input}, POST /embeddings "
            "{model, input}, GET /files, GET /batches, GET /vector_stores. A project "
            "key only sees its own project's resources."
        ),
    ),
    RestApi(
        id="cloudflare-api",
        name="Cloudflare API",
        domain="cloudflare.com",
        capability="Manage your Cloudflare zones, DNS records, Workers and cache",
        base_url="https://api.cloudflare.com/client/v4",
        auth=bearer_key("API token", "https://dash.cloudflare.com/profile/api-tokens"),
        # /user/tokens/verify names only the token's hex id; /accounts names the account.
        verify="/accounts",
        identity="result.0.name",
        guidance=(
            "Endpoints: GET /zones, GET /zones/{zone_id}/dns_records, POST "
            "/zones/{zone_id}/dns_records {type, name, content, ttl}, GET /accounts, "
            "GET /accounts/{account_id}/workers/scripts, POST "
            "/zones/{zone_id}/purge_cache {files}. Every reply wraps its data in "
            "result, with success and errors beside it."
        ),
    ),
    RestApi(
        id="twilio",
        name="Twilio",
        domain="twilio.com",
        capability="Send texts and read your Twilio messages, calls, phone numbers and usage",
        base_url="https://api.twilio.com",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(
                    name="account_sid",
                    label="Account SID",
                    input=FieldInput.TEXT,
                    placeholder="AC...",
                ),
                CredentialField(name="auth_token", label="Auth Token"),
            ],
            basic=BasicAuth(username="{account_sid}", password="{auth_token}"),  # nosec B106 -- a template naming a field
            token_url="https://console.twilio.com/",  # nosec B106 -- a page URL, not a key
        ),
        verify="/2010-04-01/Accounts.json",
        identity="accounts.0.friendly_name",
        guidance=(
            "Paths take the Account SID the user connected with. Endpoints: GET "
            "/2010-04-01/Accounts.json, GET /2010-04-01/Accounts/{sid}/Messages.json, and the "
            "same account's Calls.json, IncomingPhoneNumbers.json and Usage/Records.json. Writes "
            "take --form, never --json: POST .../Messages.json with To, From and Body."
        ),
    ),
    RestApi(
        id="sendgrid",
        name="SendGrid",
        domain="sendgrid.com",
        capability="Send email and read templates, contacts and stats with SendGrid",
        base_url="https://api.sendgrid.com/v3",
        auth=bearer_key("SendGrid API key", "https://app.sendgrid.com/settings/api_keys"),
        verify="/user/username",
        identity="username",
        guidance=(
            "Endpoints: POST /mail/send {personalizations: [{to: [{email}]}], from: "
            "{email}, subject, content: [{type, value}]}, GET /templates with "
            "generations=dynamic, GET /marketing/contacts, GET /suppression/bounces, "
            "GET /stats with start_date=YYYY-MM-DD. A restricted key answers 403 "
            "outside its scopes."
        ),
    ),
    RestApi(
        id="postmark",
        name="Postmark",
        domain="postmarkapp.com",
        capability="Send email and read messages, bounces and stats on a Postmark server",
        base_url="https://api.postmarkapp.com",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[CredentialField(name="server_token", label="Server API token")],
            headers={"X-Postmark-Server-Token": "{server_token}"},
            token_url="https://account.postmarkapp.com/servers",  # nosec B106 -- a page URL, not a key
        ),
        verify="/server",
        identity="Name",
        guidance=(
            "The token is one server's. Endpoints: POST /email {From, To, Subject, "
            "HtmlBody}, GET /messages/outbound, GET /bounces, GET /templates, GET "
            "/stats/outbound. List endpoints require count and offset query values."
        ),
    ),
    RestApi(
        id="digitalocean",
        name="DigitalOcean",
        domain="digitalocean.com",
        capability="Manage your DigitalOcean droplets, apps, domains and databases",
        base_url="https://api.digitalocean.com/v2",
        auth=bearer_key(
            "personal access token", "https://cloud.digitalocean.com/account/api/tokens"
        ),
        verify="/account",
        identity="account.email",
        guidance=(
            "Endpoints: GET /droplets, POST /droplets/{id}/actions {type: reboot}, GET "
            "/apps, GET /domains, GET /domains/{name}/records, GET /databases, GET "
            "/customers/my/balance. Lists page with per_page (max 200) and page."
        ),
    ),
    RestApi(
        id="sentry",
        name="Sentry",
        domain="sentry.io",
        capability="Read Sentry issues and events, and resolve or assign issues",
        base_url="https://sentry.io/api/0",
        auth=bearer_key("user auth token", "https://sentry.io/settings/account/api/auth-tokens/"),
        verify="/organizations/",
        identity="0.slug",
        guidance=(
            "Paths end with a slash. Endpoints: GET /organizations/, GET "
            "/organizations/{org}/projects/, GET /projects/{org}/{project}/issues/ "
            "with query=is:unresolved, GET /issues/{id}/events/latest/, PUT "
            "/organizations/{org}/issues/ with id={id} and {status: resolved}."
        ),
    ),
    RestApi(
        id="render",
        name="Render",
        domain="render.com",
        capability="Read your Render services, deploys and logs, and trigger deploys",
        base_url="https://api.render.com/v1",
        auth=bearer_key("API key", "https://dashboard.render.com/u/settings#api-keys"),
        verify="/users",
        identity="email",
        guidance=(
            "Endpoints: GET /owners, GET /services, GET /services/{id}/deploys, POST "
            "/services/{id}/deploys {}, GET /logs with ownerId and resource, GET "
            "/postgres. Lists return [{cursor, <item>}] and page with cursor and limit."
        ),
    ),
    RestApi(
        id="hetzner-cloud",
        name="Hetzner Cloud",
        domain="hetzner.cloud",
        capability="Manage servers, volumes and firewalls in a Hetzner Cloud project",
        base_url="https://api.hetzner.cloud/v1",
        auth=bearer_key("API token", "https://console.hetzner.cloud/projects"),
        # A project token names no account or project; the first server's name is the best hint.
        verify="/servers",
        verify_query="per_page=1",
        identity="servers.0.name",
        guidance=(
            "The token belongs to one project (Security, API tokens). Endpoints: GET "
            "/servers, POST /servers/{id}/actions/reboot, GET /volumes, GET "
            "/firewalls, GET /load_balancers, GET /pricing. Lists page with page and "
            "per_page."
        ),
    ),
]
