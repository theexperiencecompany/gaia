"""Catalog connectors for running a business: CRM and support, money, and email marketing, each a REST API.

Every verify path was checked against the live provider to refuse a key it never issued: Attio's
/self and Zendesk's /users/me answer 200 to one, so neither can prove a key.
"""

from app.config.connector_catalog.row import RestApi, basic_key, bearer_key, header_key
from app.models.connector_auth import AuthKind, BasicAuth, CredentialField, FieldInput, KeyAuth

SALES_AND_SUPPORT_APIS: list[RestApi] = [
    RestApi(
        id="attio",
        name="Attio",
        category="business",
        domain="attio.com",
        capability="Search and update your Attio people, companies, deals, notes and tasks",
        base_url="https://api.attio.com/v2",
        auth=bearer_key("API key", "https://docs.attio.com/rest-api/guides/authentication"),
        verify="/workspace_members",
        guidance=(
            "Endpoints: GET /objects, POST /objects/{people|companies|deals}/records/query "
            "{filter, sorts, limit}, POST /objects/records/search, POST /objects/{object}/records "
            "{data: {values}}, GET /lists, GET /notes, POST /notes, GET /tasks, POST /tasks, GET "
            "/workspace_members. Record searches are POST, so each kind asks the user once."
        ),
    ),
    RestApi(
        id="pipedrive",
        name="Pipedrive",
        category="business",
        domain="pipedrive.com",
        capability="Read and update your Pipedrive deals, people, activities and notes",
        base_url="https://api.pipedrive.com",
        auth=header_key("x-api-token", "API token", "https://app.pipedrive.com/settings/api"),
        verify="/v1/users/me",
        identity="data.company_name",
        guidance=(
            "Endpoints: GET /api/v2/deals with status=open, GET /api/v2/deals/{id}, POST "
            "/api/v2/deals {title}, PATCH /api/v2/deals/{id}, GET /api/v2/persons/search with "
            "term, GET /api/v2/activities, GET /api/v2/pipelines, GET /v1/notes, POST /v1/notes "
            "{content, deal_id}. v2 lists page with limit and cursor."
        ),
    ),
    RestApi(
        id="close",
        name="Close",
        category="business",
        domain="close.com",
        capability="Read and update your Close leads, contacts, opportunities and tasks",
        base_url="https://api.close.com/api/v1",
        auth=basic_key(
            "API key",
            "https://app.close.com/settings/developer/api-keys/",
            password="",  # nosec B106 -- Close wants the password half empty
        ),
        verify="/me/",
        identity="email",
        guidance=(
            "Paths end with a slash. Endpoints: GET /lead/ with query=text, GET /lead/{id}/, POST "
            "/lead/ {name, contacts}, GET /contact/, GET /opportunity/, POST /opportunity/, GET "
            "/task/, POST /activity/note/ {lead_id, note}. Lists page with _limit and _skip."
        ),
    ),
    RestApi(
        id="intercom",
        name="Intercom",
        category="business",
        domain="intercom.com",
        capability="Read and reply to your Intercom conversations, and look up contacts",
        base_url="https://api.intercom.io",
        auth=bearer_key("access token", "https://app.intercom.com/a/apps/_/developer-hub"),
        verify="/me",
        identity="app.name",
        allowed_host="api.intercom.io",
        guidance=(
            "Endpoints: GET /conversations, GET /conversations/{id}, POST "
            "/conversations/{id}/reply {message_type, type: admin, admin_id, body}, POST "
            "/conversations/search {query}, GET /contacts/{id}, POST /contacts/search {query}, "
            "GET /admins, GET /articles. Lists page with per_page and starting_after."
        ),
    ),
    RestApi(
        id="zendesk",
        name="Zendesk",
        category="business",
        domain="zendesk.com",
        capability="Search, read and update your Zendesk tickets and customers",
        base_url="https://{subdomain}.zendesk.com/api/v2",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(
                    name="subdomain",
                    label="Zendesk subdomain",
                    input=FieldInput.TEXT,
                    placeholder="yourcompany",
                ),
                CredentialField(
                    name="email",
                    label="Your Zendesk email",
                    input=FieldInput.TEXT,
                    placeholder="you@company.com",
                ),
                CredentialField(name="api_token", label="API token"),
            ],
            basic=BasicAuth(username="{email}/token", password="{api_token}"),  # nosec B106 -- a template naming a field
            token_url="https://support.zendesk.com/hc/en-us/articles/4408889192858",  # nosec B106 -- a page URL, not a key
        ),
        verify="/tickets/recent.json",
        allowed_host="*.zendesk.com",
        guidance=(
            "Endpoints: GET /search.json with query=type:ticket status:open, GET "
            "/tickets/{id}.json, GET /tickets/{id}/comments.json, PUT /tickets/{id}.json {ticket: "
            "{status, comment: {body, public}}}, POST /tickets.json {ticket: {subject, comment}}, "
            "GET /users/{id}.json. A comment with public true emails the customer."
        ),
    ),
    RestApi(
        id="freshdesk",
        name="Freshdesk",
        category="business",
        domain="freshdesk.com",
        capability="Read, reply to and update your Freshdesk tickets and contacts",
        base_url="https://{subdomain}.freshdesk.com/api/v2",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(
                    name="subdomain",
                    label="Freshdesk subdomain",
                    input=FieldInput.TEXT,
                    placeholder="example",
                ),
                CredentialField(name="api_key", label="API key"),
            ],
            basic=BasicAuth(username="{api_key}", password="X"),  # nosec B106 -- the filler Freshdesk documents
            token_url="https://support.freshdesk.com/support/solutions/articles/215517",  # nosec B106 -- a page URL, not a key
        ),
        verify="/agents/me",
        identity="contact.email",
        allowed_host="*.freshdesk.com",
        guidance=(
            "Endpoints: GET /tickets, GET /tickets/{id} with include=conversations, POST "
            "/tickets/{id}/reply {body}, POST /tickets/{id}/notes {body, private}, PUT "
            "/tickets/{id} {status, priority}, GET /contacts, GET /search/tickets with "
            'query="status:2" in double quotes. A reply emails the customer.'
        ),
    ),
    RestApi(
        id="hunter",
        name="Hunter",
        category="business",
        domain="hunter.io",
        capability="Find and verify work email addresses, and read your Hunter leads",
        base_url="https://api.hunter.io/v2",
        auth=header_key("X-API-KEY", "API key", "https://hunter.io/api-keys"),
        verify="/account",
        identity="data.email",
        guidance=(
            "Endpoints: GET /domain-search with domain, GET /email-finder with domain, first_name "
            "and last_name, GET /email-verifier with email, GET /leads, POST /leads {email, "
            "first_name, company}, GET /account for credits left. Searches spend credits."
        ),
    ),
    RestApi(
        id="instantly",
        name="Instantly",
        category="business",
        domain="instantly.ai",
        capability="Read your Instantly campaigns, replies and stats, and manage leads",
        base_url="https://api.instantly.ai/api/v2",
        auth=bearer_key("API key", "https://app.instantly.ai/app/settings/integrations"),
        verify="/workspaces/current",
        identity="name",
        guidance=(
            "Endpoints: GET /campaigns, GET /campaigns/{id}, GET /campaigns/analytics, POST "
            "/campaigns/{id}/pause, POST /campaigns/{id}/activate, GET /accounts, GET /emails. "
            "Activating a campaign sends email. Lists page with limit and starting_after."
        ),
    ),
]

MONEY_APIS: list[RestApi] = [
    RestApi(
        id="mercury",
        name="Mercury",
        category="business",
        domain="mercury.com",
        capability="Read your Mercury balances, transactions and recipients",
        base_url="https://api.mercury.com/api/v1",
        auth=bearer_key("API token", "https://app.mercury.com/settings/tokens"),
        verify="/organization",
        identity="organization.legalBusinessName",
        guidance=(
            "Endpoints: GET /accounts, GET /account/{id}/transactions with start and end, GET "
            "/transactions, GET /recipients. A read-only token is enough for all of these and "
            "is the one to ask for: a read-write token can move money."
        ),
    ),
    RestApi(
        id="brex",
        name="Brex",
        category="business",
        domain="brex.com",
        capability="Read your Brex card and cash transactions, balances and expenses",
        base_url="https://api.brex.com",
        auth=bearer_key("user token", "https://dashboard.brex.com/settings/developer"),
        verify="/v2/users/me",
        identity="email",
        guidance=(
            "Endpoints: GET /v2/accounts/cash, GET /v2/accounts/card, GET "
            "/v2/transactions/card/primary, GET /v2/transactions/cash/{id}, GET "
            "/v1/expenses/card, GET /v2/users. Money is {amount in cents, currency}. Lists page "
            "with limit and cursor."
        ),
    ),
    RestApi(
        id="wise",
        name="Wise",
        category="business",
        domain="wise.com",
        capability="Read your Wise balances, transfers and exchange rates",
        base_url="https://api.wise.com",
        auth=bearer_key("API token", "https://wise.com/settings/api-tokens"),
        verify="/v1/me",
        identity="name",
        guidance=(
            "Start at GET /v2/profiles for the profile id. Endpoints: GET "
            "/v4/profiles/{id}/balances with types=STANDARD, GET /v1/transfers with profile={id}, "
            "GET /v1/transfers/{id}, GET /v1/rates with source=USD and target=EUR. Reads only."
        ),
    ),
    RestApi(
        id="lemon-squeezy",
        name="Lemon Squeezy",
        category="business",
        domain="lemonsqueezy.com",
        capability="Read your Lemon Squeezy orders, subscriptions, customers and products",
        base_url="https://api.lemonsqueezy.com/v1",
        auth=bearer_key("API key", "https://app.lemonsqueezy.com/settings/api"),
        verify="/users/me",
        identity="data.attributes.email",
        guidance=(
            "Endpoints: GET /stores, GET /orders, GET /subscriptions, GET /customers, GET "
            "/products, GET /discounts, POST /discounts. Lists filter with filter[store_id] and "
            "page with page[number]. Writes take JSON:API bodies, so add --header "
            "Content-Type:application/vnd.api+json."
        ),
    ),
    RestApi(
        id="paddle",
        name="Paddle",
        category="business",
        domain="paddle.com",
        capability="Read and manage your Paddle subscriptions, transactions and customers",
        base_url="https://api.paddle.com",
        auth=bearer_key("API key", "https://vendors.paddle.com/authentication-v2"),
        verify="/products",
        verify_query="per_page=1",
        guidance=(
            "Live keys only. Endpoints: GET /subscriptions with status=active, GET "
            "/transactions, GET /customers with search, GET /products, GET /prices, POST "
            "/subscriptions/{id}/cancel {effective_from}, POST /adjustments for refunds. Lists "
            "page with per_page and after; amounts are strings in the smallest unit."
        ),
    ),
    RestApi(
        id="revenuecat",
        name="RevenueCat",
        category="business",
        domain="revenuecat.com",
        capability="Read your app's MRR, subscribers and customers from RevenueCat",
        base_url="https://api.revenuecat.com/v2",
        auth=bearer_key("v2 secret API key", "https://app.revenuecat.com/"),
        verify="/projects",
        identity="items.0.name",
        guidance=(
            "Start at GET /projects for the project id. Endpoints: GET "
            "/projects/{id}/metrics/overview for MRR and active subscriptions, GET "
            "/projects/{id}/customers, GET /projects/{id}/customers/{id}/subscriptions, GET "
            "/projects/{id}/products. The key must be a v2 secret key."
        ),
    ),
    RestApi(
        id="gumroad",
        name="Gumroad",
        category="business",
        domain="gumroad.com",
        capability="Read your Gumroad sales, products and subscribers",
        base_url="https://api.gumroad.com/v2",
        auth=bearer_key("access token", "https://gumroad.com/settings/advanced"),
        verify="/user",
        identity="user.email",
        guidance=(
            "Endpoints: GET /products, GET /sales with after=YYYY-MM-DD and page_key, GET "
            "/sales/{id}, GET /products/{id}/subscribers, PUT /sales/{id}/refund. Create the "
            "token on an application in Settings, Advanced."
        ),
    ),
    RestApi(
        id="ynab",
        name="YNAB",
        category="lifestyle",
        domain="ynab.com",
        capability="Read your YNAB budget, accounts and categories, and add transactions",
        base_url="https://api.ynab.com/v1",
        auth=bearer_key("personal access token", "https://app.ynab.com/settings/developer"),
        verify="/plans",
        identity="data.plans.0.name",
        guidance=(
            "Endpoints: GET /plans, GET /plans/{id}/accounts, GET /plans/{id}/categories, GET "
            "/plans/{id}/months/{YYYY-MM-01}, GET /plans/{id}/transactions with since_date, POST "
            "/plans/{id}/transactions {transaction}. Amounts are milliunits: 1000 is 1.00."
        ),
    ),
]

EMAIL_MARKETING_APIS: list[RestApi] = [
    RestApi(
        id="mailchimp",
        name="Mailchimp",
        category="business",
        domain="mailchimp.com",
        capability="Read your Mailchimp audiences, campaigns and reports, and add subscribers",
        base_url="https://{data_center}.api.mailchimp.com/3.0",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(
                    name="data_center",
                    label="Data center (the end of your key)",
                    input=FieldInput.TEXT,
                    placeholder="us19",
                ),
                CredentialField(name="api_key", label="API key"),
            ],
            basic=BasicAuth(username="gaia", password="{api_key}"),  # nosec B106 -- a template naming a field
            token_url="https://admin.mailchimp.com/account/api/",  # nosec B106 -- a page URL, not a key
        ),
        verify="/",
        identity="account_name",
        allowed_host="*.api.mailchimp.com",
        guidance=(
            "Endpoints: GET /lists, GET /lists/{id}/members, POST /lists/{id}/members "
            "{email_address, status}, GET /campaigns, GET /reports/{campaign_id}, POST "
            "/campaigns, POST /campaigns/{id}/actions/send. Sending emails the whole audience. "
            "Lists page with count and offset."
        ),
    ),
    RestApi(
        id="kit",
        name="Kit",
        category="business",
        domain="kit.com",
        capability="Read your Kit subscribers, broadcasts and stats, and draft broadcasts",
        base_url="https://api.kit.com/v4",
        auth=header_key(
            "X-Kit-Api-Key",
            "v4 API key",
            "https://app.kit.com/account_settings/developer_settings",
        ),
        verify="/account",
        identity="account.name",
        guidance=(
            "Endpoints: GET /subscribers, POST /subscribers {email_address}, GET /broadcasts, GET "
            "/broadcasts/{id}/stats, POST /broadcasts {subject, content, send_at: null} for a "
            "draft, GET /tags, GET /forms, GET /sequences. Lists page with per_page and after."
        ),
    ),
    RestApi(
        id="beehiiv",
        name="beehiiv",
        category="business",
        domain="beehiiv.com",
        capability="Read your beehiiv posts, subscribers and stats, and add subscribers",
        base_url="https://api.beehiiv.com/v2",
        auth=bearer_key("API key", "https://app.beehiiv.com/settings/workspace/api"),
        verify="/publications",
        identity="data.0.name",
        guidance=(
            "Start at GET /publications for the publication id. Endpoints: GET "
            "/publications/{id} with expand=stats, GET /publications/{id}/posts with "
            "expand=stats, GET /publications/{id}/subscriptions, POST "
            "/publications/{id}/subscriptions {email}."
        ),
    ),
    RestApi(
        id="brevo",
        name="Brevo",
        category="business",
        domain="brevo.com",
        capability="Send email and manage contacts and campaigns with Brevo",
        base_url="https://api.brevo.com/v3",
        auth=header_key("api-key", "API key", "https://app.brevo.com/settings/keys/api"),
        verify="/account",
        identity="email",
        guidance=(
            "Endpoints: GET /contacts, POST /contacts {email, listIds}, GET /contacts/lists, GET "
            "/emailCampaigns with statistics=globalStats, POST /smtp/email {sender, to, subject, "
            "htmlContent}, GET /smtp/statistics/events. Lists page with limit and offset."
        ),
    ),
    RestApi(
        id="loops",
        name="Loops",
        category="business",
        domain="loops.so",
        capability="Manage Loops contacts, trigger events and read your campaigns",
        base_url="https://app.loops.so/api/v1",
        auth=bearer_key("API key", "https://app.loops.so/settings?page=api"),
        verify="/api-key",
        identity="teamName",
        guidance=(
            "Endpoints: GET /contacts/find with email, POST /contacts/create {email, firstName}, "
            "POST /events/send {email, eventName}, GET /lists, GET /campaigns, GET "
            "/campaigns/{id}/metrics. An event can send the user email."
        ),
    ),
]

BUSINESS_APIS: list[RestApi] = [*SALES_AND_SUPPORT_APIS, *MONEY_APIS, *EMAIL_MARKETING_APIS]
