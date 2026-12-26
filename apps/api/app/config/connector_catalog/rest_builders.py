"""Catalog connectors for running a company's product: hosting and monitoring, analytics, billing and market data, each a REST API.

Every verify path was checked against the live provider to refuse a key it never issued.
"""

from app.config.connector_catalog.row import RestApi, bearer_key, header_key
from app.constants.integrations import IntegrationCategory
from app.models.connector_auth import AuthKind, BasicAuth, CredentialField, FieldInput, KeyAuth

HOSTING_AND_MONITORING_APIS: list[RestApi] = [
    RestApi(
        id="linode",
        name="Linode",
        domain="linode.com",
        capability="Read your Linode servers, domains and invoices, and reboot servers",
        base_url="https://api.linode.com/v4",
        auth=bearer_key("personal access token", "https://cloud.linode.com/profile/tokens"),
        verify="/profile",
        identity="email",
        guidance=(
            "Endpoints: GET /linode/instances, GET /linode/instances/{linodeId}/stats, POST "
            "/linode/instances/{linodeId}/reboot, GET /domains, GET /account/invoices, GET "
            "/account/events. Lists page with page and page_size."
        ),
        actions=(
            ("Servers", "GET /linode/instances"),
            ("Server statistics", "GET /linode/instances/{linodeId}/stats"),
            ("Domains", "GET /domains"),
            ("Invoices", "GET /account/invoices"),
            ("Recent activity", "GET /account/events"),
            ("Reboot a server", "POST /linode/instances/{linodeId}/reboot"),
        ),
    ),
    RestApi(
        id="bunny",
        name="Bunny.net",
        domain="bunny.net",
        capability="Read your bunny.net zones and traffic, and clear the CDN cache",
        base_url="https://api.bunny.net",
        auth=header_key("AccessKey", "account API key", "https://dash.bunny.net/account/api-key"),
        verify="/pullzone",
        verify_query="perPage=5",
        guidance=(
            "Endpoints: GET /pullzone, GET /storagezone, GET /dnszone, GET /statistics with "
            "dateFrom and dateTo, GET /billing, POST /pullzone/{id}/purgeCache {}, POST /purge "
            "with url."
        ),
        actions=(
            ("CDN zones", "GET /pullzone"),
            ("Storage zones", "GET /storagezone"),
            ("DNS zones", "GET /dnszone"),
            ("Traffic statistics", "GET /statistics"),
            ("Billing", "GET /billing"),
            ("Clear a zone's cache", "POST /pullzone/{id}/purgeCache"),
        ),
    ),
    RestApi(
        id="axiom",
        name="Axiom",
        domain="axiom.co",
        capability="Query your Axiom logs and read your datasets, monitors and dashboards",
        base_url="https://api.axiom.co",
        auth=bearer_key("API token", "https://axiom.co/docs/reference/tokens"),
        verify="/v2/datasets",
        guidance=(
            "Make the token under Settings, API tokens. Endpoints: GET /v2/datasets, POST "
            "/v1/datasets/_apl with format=tabular {apl, startTime, endTime} runs a query, GET "
            "/v2/monitors, GET /v2/dashboards, GET /v2/notifiers."
        ),
        actions=(
            ("Datasets", "GET /v2/datasets"),
            ("Query logs", "POST /v1/datasets/_apl"),
            ("Monitors", "GET /v2/monitors"),
            ("Dashboards", "GET /v2/dashboards"),
            ("Alert channels", "GET /v2/notifiers"),
        ),
    ),
    RestApi(
        id="checkly",
        name="Checkly",
        domain="checklyhq.com",
        capability="Read your Checkly uptime checks and their results, and run checks",
        base_url="https://api.checklyhq.com/v1",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(name="account_id", label="Account ID", input=FieldInput.TEXT),
                CredentialField(name="api_key", label="API key"),
            ],
            headers={"Authorization": "Bearer {api_key}", "X-Checkly-Account": "{account_id}"},
            token_url="https://app.checklyhq.com/settings/user/api-keys",  # nosec B106 -- a page URL, not a key
        ),
        verify="/accounts",
        identity="0.name",
        guidance=(
            "Endpoints: GET /checks, GET /check-statuses, GET /check-results/{checkId}, GET "
            "/dashboards, POST /triggers/checks/{checkId} runs a check now, PUT "
            "/checks/api/{id} {activated} pauses or resumes one."
        ),
        actions=(
            ("Checks", "GET /checks"),
            ("Which checks are failing", "GET /check-statuses"),
            ("Check results", "GET /check-results/{checkId}"),
            ("Dashboards", "GET /dashboards"),
            ("Run a check now", "POST /triggers/checks/{checkId}"),
            ("Change an API check", "PUT /checks/api/{id}"),
        ),
    ),
]

ANALYTICS_APIS: list[RestApi] = [
    RestApi(
        id="fathom-analytics",
        name="Fathom Analytics",
        category=IntegrationCategory.ANALYTICS,
        domain="usefathom.com",
        capability="Read your Fathom Analytics sites, visitors and pageview reports",
        base_url="https://api.usefathom.com/v1",
        auth=bearer_key("API token", "https://app.usefathom.com/api"),
        verify="/account",
        identity="email",
        guidance=(
            "Endpoints: GET /sites, GET /aggregations with entity=pageview, entity_id and "
            "aggregates=visits,uniques,pageviews, GET /current_visitors with site_id, GET "
            "/sites/{site_id}/events, POST /sites {name}."
        ),
        actions=(
            ("Sites", "GET /sites"),
            ("Traffic reports", "GET /aggregations"),
            ("Visitors right now", "GET /current_visitors"),
            ("Events", "GET /sites/{site_id}/events"),
            ("Add a site", "POST /sites"),
        ),
    ),
    RestApi(
        id="umami",
        name="Umami",
        category=IntegrationCategory.ANALYTICS,
        domain="umami.is",
        capability="Read your Umami Cloud websites, visitors and top pages",
        base_url="https://api.umami.is/v1",
        auth=header_key("x-umami-api-key", "API key", "https://docs.umami.is/docs/cloud/api-key"),
        verify="/websites",
        guidance=(
            "Times are Unix milliseconds. Endpoints: GET /websites, GET /websites/{id}/stats with "
            "startAt and endAt, GET /websites/{id}/pageviews with unit and timezone, GET "
            "/websites/{id}/metrics with type=path or referrer, GET /websites/{id}/active, POST "
            "/websites {name, domain}."
        ),
        actions=(
            ("Websites", "GET /websites"),
            ("Traffic summary", "GET /websites/{id}/stats"),
            ("Pageviews over time", "GET /websites/{id}/pageviews"),
            ("Top pages and sources", "GET /websites/{id}/metrics"),
            ("Visitors right now", "GET /websites/{id}/active"),
            ("Add a website", "POST /websites"),
        ),
    ),
]

BILLING_AND_MARKET_APIS: list[RestApi] = [
    RestApi(
        id="chargebee",
        name="Chargebee",
        category=IntegrationCategory.FINANCE,
        domain="chargebee.com",
        capability="Read your Chargebee customers, subscriptions and invoices, and cancel plans",
        base_url="https://{site}.chargebee.com/api/v2",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(
                    name="site",
                    label="Chargebee site name",
                    input=FieldInput.TEXT,
                    placeholder="yourcompany-test",
                ),
                CredentialField(name="api_key", label="API key"),
            ],
            basic=BasicAuth(username="{api_key}", password=""),
            token_url="https://apidocs.chargebee.com/docs/api/auth",  # nosec B106 -- a page URL, not a key
        ),
        verify="/customers",
        verify_query="limit=1",
        allowed_host="*.chargebee.com",
        guidance=(
            "Bodies are form fields, so send --form, not --json. Endpoints: GET /customers, GET "
            "/subscriptions, GET /invoices, GET /transactions, GET /item_prices, POST /customers, "
            "POST /subscriptions/{id}/cancel_for_items with end_of_term=true. Lists page with "
            "limit and offset."
        ),
        actions=(
            ("Customers", "GET /customers"),
            ("Subscriptions", "GET /subscriptions"),
            ("Invoices", "GET /invoices"),
            ("Payments", "GET /transactions"),
            ("Prices", "GET /item_prices"),
            ("Add a customer", "POST /customers"),
            ("Cancel a subscription", "POST /subscriptions/{id}/cancel_for_items"),
        ),
    ),
    RestApi(
        id="recurly",
        name="Recurly",
        category=IntegrationCategory.FINANCE,
        domain="recurly.com",
        capability="Read your Recurly accounts, subscriptions and invoices, and cancel plans",
        base_url="https://v3.recurly.com",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[CredentialField(name="api_key", label="private API key")],
            # Recurly refuses a plain JSON Accept with a 406: the API version lives in it.
            headers={"Accept": "application/vnd.recurly.v2021-02-25"},
            basic=BasicAuth(username="{api_key}", password=""),
            token_url="https://app.recurly.com/go/developer/api_keys",  # nosec B106 -- a page URL, not a key
        ),
        verify="/sites",
        identity="data.0.subdomain",
        guidance=(
            "Endpoints: GET /accounts, GET /subscriptions, GET /invoices, GET /plans, GET /transactions, PUT "
            "/subscriptions/{subscription_id}/cancel. EU accounts live on another host this "
            "connector does not reach."
        ),
        actions=(
            ("Customer accounts", "GET /accounts"),
            ("Subscriptions", "GET /subscriptions"),
            ("Invoices", "GET /invoices"),
            ("Plans", "GET /plans"),
            ("Payments", "GET /transactions"),
            ("Cancel a subscription", "PUT /subscriptions/{subscription_id}/cancel"),
        ),
    ),
    RestApi(
        id="polar",
        name="Polar",
        category=IntegrationCategory.FINANCE,
        domain="polar.sh",
        capability="Read your Polar sales, subscriptions and customers, and sell products",
        base_url="https://api.polar.sh/v1",
        auth=bearer_key(
            "organization access token",
            "https://polar.sh/to/dashboard/settings/access-tokens",
        ),
        verify="/organizations/",
        identity="items.0.name",
        guidance=(
            "Keep the trailing slash. Endpoints: GET /products/, GET /orders/, GET "
            "/subscriptions/, GET /customers/, GET /metrics/ with start_date, end_date and "
            "interval, POST /checkouts/ {products: [id]} makes a payment link. Lists page with "
            "page and limit."
        ),
        actions=(
            ("Products", "GET /products/"),
            ("Orders", "GET /orders/"),
            ("Subscriptions", "GET /subscriptions/"),
            ("Customers", "GET /customers/"),
            ("Revenue figures", "GET /metrics/"),
            ("Create a payment link", "POST /checkouts/"),
        ),
    ),
    RestApi(
        id="dodo-payments",
        name="Dodo Payments",
        category=IntegrationCategory.FINANCE,
        domain="dodopayments.com",
        capability="Read your Dodo Payments sales, subscriptions, customers and payouts",
        base_url="https://live.dodopayments.com",
        auth=bearer_key(
            "live mode API key", "https://docs.dodopayments.com/api-reference/introduction"
        ),
        verify="/brands",
        identity="items.0.name",
        guidance=(
            "Make the key under Developer, API Keys in live mode. Endpoints: GET /payments, GET "
            "/subscriptions, GET /customers, GET /products, GET /refunds, GET /disputes, GET "
            "/payouts, POST /refunds {payment_id}. Lists page with page_size and page_number."
        ),
        actions=(
            ("Payments", "GET /payments"),
            ("Subscriptions", "GET /subscriptions"),
            ("Customers", "GET /customers"),
            ("Products", "GET /products"),
            ("Disputes", "GET /disputes"),
            ("Payouts", "GET /payouts"),
            ("Refund a payment", "POST /refunds"),
        ),
    ),
    RestApi(
        id="lunch-money",
        name="Lunch Money",
        category=IntegrationCategory.FINANCE,
        domain="lunchmoney.app",
        capability="Read your Lunch Money transactions and budget, and add or fix entries",
        base_url="https://api.lunchmoney.dev/v2",
        auth=bearer_key("access token", "https://my.lunchmoney.app/developers"),
        verify="/me",
        identity="email",
        guidance=(
            "Endpoints: GET /transactions with start_date and end_date, GET /categories, GET "
            "/recurring_items, GET /summary with start_date and end_date, GET /manual_accounts, "
            "GET /plaid_accounts, POST /transactions {transactions: [...]}, PUT /transactions/{id}."
        ),
        actions=(
            ("Transactions", "GET /transactions"),
            ("Budget summary", "GET /summary"),
            ("Categories", "GET /categories"),
            ("Recurring expenses", "GET /recurring_items"),
            ("Accounts", "GET /manual_accounts"),
            ("Add transactions", "POST /transactions"),
            ("Update a transaction", "PUT /transactions/{id}"),
        ),
    ),
    RestApi(
        id="finnhub",
        name="Finnhub",
        category=IntegrationCategory.FINANCE,
        domain="finnhub.io",
        capability="Look up stock prices, company news and earnings dates",
        base_url="https://finnhub.io/api/v1",
        auth=header_key("X-Finnhub-Token", "API key", "https://finnhub.io/dashboard"),
        verify="/stock/profile2",
        verify_query="symbol=AAPL",
        guidance=(
            "Endpoints: GET /search with q, GET /quote with symbol, GET /stock/profile2 with "
            "symbol, GET /company-news with symbol, from and to, GET /calendar/earnings with from "
            "and to, GET /stock/recommendation with symbol."
        ),
        actions=(
            ("Find a company", "GET /search"),
            ("Share price", "GET /quote"),
            ("Company profile", "GET /stock/profile2"),
            ("Company news", "GET /company-news"),
            ("Earnings dates", "GET /calendar/earnings"),
            ("Analyst ratings", "GET /stock/recommendation"),
        ),
    ),
]

BUILDER_APIS: list[RestApi] = [
    *HOSTING_AND_MONITORING_APIS,
    *ANALYTICS_APIS,
    *BILLING_AND_MARKET_APIS,
]
