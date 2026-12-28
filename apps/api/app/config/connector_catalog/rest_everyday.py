"""Catalog connectors for daily work and life: signing, support, projects, orders and personal tools, each a REST API.

Every verify path was checked against the live provider to refuse a key it never issued.
"""

from app.config.connector_catalog.row import RestApi, basic_key, bearer_key, header_key
from app.constants.integrations import IntegrationCategory
from app.models.connector_auth import AuthKind, CredentialField, FieldInput, KeyAuth

CLIENT_WORK_APIS: list[RestApi] = [
    RestApi(
        id="pandadoc",
        name="PandaDoc",
        category=IntegrationCategory.PRODUCTIVITY,
        domain="pandadoc.com",
        capability="Track your PandaDoc proposals and contracts, and send them for signing",
        base_url="https://api.pandadoc.com/public/v1",
        auth=header_key(
            "Authorization",
            "API key",
            "https://developers.pandadoc.com/reference/api-key-authentication-process",
            "API-Key {api_key}",
        ),
        verify="/members/current",
        identity="email",
        guidance=(
            "Make the key on the Developer Dashboard's Configuration page. Endpoints: GET "
            "/documents with q and status, GET /documents/{document_id}/details, GET /templates, "
            "GET /contacts, POST /documents/{document_id}/send {message, silent}, POST "
            "/documents/{document_id}/send-reminder. Sending emails the recipients."
        ),
        actions=(
            ("Documents", "GET /documents"),
            ("Document details", "GET /documents/{document_id}/details"),
            ("Templates", "GET /templates"),
            ("Contacts", "GET /contacts"),
            ("Send a document", "POST /documents/{document_id}/send"),
            ("Remind signers", "POST /documents/{document_id}/send-reminder"),
        ),
    ),
    RestApi(
        id="dropbox-sign",
        name="Dropbox Sign",
        category=IntegrationCategory.PRODUCTIVITY,
        domain="sign.dropbox.com",
        capability="Track your Dropbox Sign requests, send from templates and remind signers",
        base_url="https://api.hellosign.com/v3",
        auth=basic_key("API key", "https://app.hellosign.com/home/myAccount#api", ""),
        verify="/account",
        identity="account.email_address",
        guidance=(
            "Endpoints: GET /signature_request/list, GET /signature_request/{signature_request_id}, "
            "GET /template/list, POST /signature_request/send_with_template {template_ids, signers: "
            "[{role, name, email_address}]}, POST /signature_request/remind/{signature_request_id} "
            "{email_address}. Sending emails the signers."
        ),
        actions=(
            ("Signature requests", "GET /signature_request/list"),
            ("A request's status", "GET /signature_request/{signature_request_id}"),
            ("Templates", "GET /template/list"),
            ("Send from a template", "POST /signature_request/send_with_template"),
            ("Remind a signer", "POST /signature_request/remind/{signature_request_id}"),
        ),
    ),
    RestApi(
        id="front",
        name="Front",
        category=IntegrationCategory.SUPPORT,
        domain="front.com",
        capability="Read your Front shared inboxes, draft replies and comment on threads",
        base_url="https://api2.frontapp.com",
        auth=bearer_key("API token", "https://dev.frontapp.com/docs/create-and-revoke-api-tokens"),
        verify="/me",
        identity="name",
        guidance=(
            "An admin makes the token under Settings, Developers. Endpoints: GET /inboxes, GET "
            "/conversations, GET /conversations/search/{query}, GET "
            "/conversations/{id}/messages, GET /contacts, POST /conversations/{id}/comments "
            "{body}, POST /conversations/{id}/drafts {body, channel_id}, PATCH "
            "/conversations/{id}. POST /conversations/{id}/messages sends to the customer."
        ),
        actions=(
            ("Inboxes", "GET /inboxes"),
            ("Conversations", "GET /conversations"),
            ("Messages in a conversation", "GET /conversations/{id}/messages"),
            ("Contacts", "GET /contacts"),
            ("Add an internal comment", "POST /conversations/{id}/comments"),
            ("Draft a reply", "POST /conversations/{id}/drafts"),
            ("Send a reply", "POST /conversations/{id}/messages"),
            ("Update a conversation", "PATCH /conversations/{id}"),
        ),
    ),
    RestApi(
        id="capsule",
        name="Capsule CRM",
        category=IntegrationCategory.SALES,
        domain="capsulecrm.com",
        capability="Read and update your Capsule contacts, deals and follow-up tasks",
        base_url="https://api.capsulecrm.com/api/v2",
        auth=bearer_key(
            "API authentication token",
            "https://developer.capsulecrm.com/v2/overview/authentication",
        ),
        verify="/users/current",
        identity="user.username",
        guidance=(
            "Make the token under My Preferences, API Authentication Tokens. Endpoints: GET "
            "/parties, GET /parties/search with q, POST /parties {party}, PUT /parties/{partyId}, "
            "GET /opportunities, GET /tasks, POST /tasks {task}, PUT /tasks/{taskId}."
        ),
        actions=(
            ("Contacts", "GET /parties"),
            ("Search contacts", "GET /parties/search"),
            ("Deals", "GET /opportunities"),
            ("Tasks", "GET /tasks"),
            ("Add a contact", "POST /parties"),
            ("Update a contact", "PUT /parties/{partyId}"),
            ("Add a task", "POST /tasks"),
        ),
    ),
    RestApi(
        id="smartsheet",
        name="Smartsheet",
        category=IntegrationCategory.TASKS,
        domain="smartsheet.com",
        capability="Search and read your Smartsheet sheets, and add or update rows",
        base_url="https://api.smartsheet.com/2.0",
        auth=bearer_key(
            "API access token",
            "https://developers.smartsheet.com/api/smartsheet/guides/basics/authentication",
        ),
        verify="/users/me",
        identity="email",
        guidance=(
            "Make the token under Account, Apps & Integrations, API Access. Endpoints: GET "
            "/sheets, GET /sheets/{sheetId}, GET /search with query, POST /sheets/{sheetId}/rows "
            "[{toBottom: true, cells: [{columnId, value}]}], PUT /sheets/{sheetId}/rows. EU "
            "accounts live on another host this connector does not reach."
        ),
        actions=(
            ("Sheets", "GET /sheets"),
            ("Rows in a sheet", "GET /sheets/{sheetId}"),
            ("Search", "GET /search"),
            ("Add rows", "POST /sheets/{sheetId}/rows"),
            ("Update rows", "PUT /sheets/{sheetId}/rows"),
        ),
    ),
    RestApi(
        id="savvycal",
        name="SavvyCal",
        category=IntegrationCategory.EMAIL_CALENDAR,
        domain="savvycal.com",
        capability="Read your SavvyCal bookings and scheduling links, and book or cancel",
        base_url="https://api.savvycal.com/v2",
        auth=bearer_key("personal access token", "https://savvycal.com/developers"),
        verify="/me",
        identity="data.email",
        guidance=(
            "Endpoints: GET /events, GET /events/{event_id}, GET /links, GET "
            "/links/{link_id}/slots, GET /contacts, POST /links {name}, POST "
            "/links/{link_id}/disable, POST /events/{event_id}/cancel."
        ),
        actions=(
            ("Bookings", "GET /events"),
            ("Scheduling links", "GET /links"),
            ("Open times on a link", "GET /links/{link_id}/slots"),
            ("Contacts", "GET /contacts"),
            ("Create a link", "POST /links"),
            ("Turn a link off", "POST /links/{link_id}/disable"),
            ("Cancel a booking", "POST /events/{event_id}/cancel"),
        ),
    ),
]

ORDER_APIS: list[RestApi] = [
    RestApi(
        id="printful",
        name="Printful",
        category=IntegrationCategory.PRODUCTIVITY,
        domain="printful.com",
        capability="Read your Printful orders and products, and confirm orders for printing",
        base_url="https://api.printful.com",
        auth=bearer_key("private token", "https://developers.printful.com/tokens"),
        verify="/stores",
        identity="result.0.name",
        guidance=(
            "A token covering several stores needs --header X-PF-Store-Id:<id> from GET /stores. "
            "Endpoints: GET /orders, GET /orders/{id}, GET /store/products, POST /shipping/rates "
            "{recipient, items}, POST /orders/{id}/confirm, which charges the user."
        ),
        actions=(
            ("Stores", "GET /stores"),
            ("Orders", "GET /orders"),
            ("Store products", "GET /store/products"),
            ("Shipping rates", "POST /shipping/rates"),
            ("Confirm an order", "POST /orders/{id}/confirm"),
        ),
    ),
    RestApi(
        id="easypost",
        name="EasyPost",
        category=IntegrationCategory.PRODUCTIVITY,
        domain="easypost.com",
        capability="Compare shipping rates, buy labels and track parcels with EasyPost",
        base_url="https://api.easypost.com/v2",
        auth=basic_key("API key", "https://docs.easypost.com/docs/api-keys", ""),
        verify="/addresses",
        verify_query="page_size=1",
        guidance=(
            "Endpoints: GET /shipments with page_size, GET /trackers, POST /trackers {tracker: "
            "{tracking_code, carrier}}, POST /shipments {shipment: {to_address, from_address, "
            "parcel}} returns rates, POST /shipments/{id}/buy {rate} charges the user."
        ),
        actions=(
            ("Shipments", "GET /shipments"),
            ("Tracked parcels", "GET /trackers"),
            ("Track a parcel", "POST /trackers"),
            ("Get shipping rates", "POST /shipments"),
            ("Buy a label", "POST /shipments/{id}/buy"),
        ),
    ),
]

PERSONAL_APIS: list[RestApi] = [
    RestApi(
        id="zotero",
        name="Zotero",
        category=IntegrationCategory.FILES_NOTES,
        domain="zotero.org",
        capability="Search your Zotero research library and save new references",
        base_url="https://api.zotero.org",
        auth=header_key("Zotero-API-Key", "private key", "https://www.zotero.org/settings/keys"),
        verify="/keys/current",
        identity="username",
        guidance=(
            "GET /keys/current gives userID. Endpoints: GET /users/{userID}/items with q and "
            "limit, GET /users/{userID}/items/{itemKey}/children, GET /users/{userID}/collections, "
            "GET /users/{userID}/tags, POST /users/{userID}/items [{itemType, title, url}]."
        ),
        actions=(
            ("Saved references", "GET /users/{userID}/items"),
            ("Notes and files on a reference", "GET /users/{userID}/items/{itemKey}/children"),
            ("Collections", "GET /users/{userID}/collections"),
            ("Tags", "GET /users/{userID}/tags"),
            ("Save a reference", "POST /users/{userID}/items"),
        ),
    ),
    RestApi(
        id="habitica",
        name="Habitica",
        category=IntegrationCategory.TASKS,
        domain="habitica.com",
        capability="Read your Habitica habits, dailies and to-dos, and tick them off",
        base_url="https://habitica.com/api/v3",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(name="user_id", label="User ID", input=FieldInput.TEXT),
                CredentialField(name="api_key", label="API Token"),
            ],
            headers={
                "x-api-user": "{user_id}",
                "x-api-key": "{api_key}",
                "x-client": "{user_id}-gaia",
            },
            token_url="https://habitica.com/user/settings/siteData",  # nosec B106 -- a page URL, not a key
        ),
        verify="/user",
        identity="data.profile.name",
        guidance=(
            "Endpoints: GET /tasks/user with type=todos, dailys or habits, POST /tasks/user {text, "
            "type: todo, notes, date}, PUT /tasks/{taskId}, POST /tasks/{taskId}/score/up."
        ),
        actions=(
            ("Your character", "GET /user"),
            ("Tasks and habits", "GET /tasks/user"),
            ("Add a task", "POST /tasks/user"),
            ("Edit a task", "PUT /tasks/{taskId}"),
            ("Tick a task off", "POST /tasks/{taskId}/score/up"),
        ),
    ),
    RestApi(
        id="vimeo",
        name="Vimeo",
        category=IntegrationCategory.MARKETING,
        domain="vimeo.com",
        capability="Read your Vimeo videos and comments, and edit video details",
        base_url="https://api.vimeo.com",
        auth=bearer_key("personal access token", "https://developer.vimeo.com/apps"),
        verify="/me",
        identity="name",
        guidance=(
            "Create an app, then generate a personal access token on its page. Endpoints: GET "
            "/me/videos with query, GET /videos/{video_id}, GET /videos/{video_id}/texttracks, GET "
            "/videos/{video_id}/comments, GET /me/projects for folders, PATCH /videos/{video_id} "
            "{name, description}, POST /videos/{video_id}/comments {text}."
        ),
        actions=(
            ("Videos", "GET /me/videos"),
            ("Video details", "GET /videos/{video_id}"),
            ("Captions", "GET /videos/{video_id}/texttracks"),
            ("Comments", "GET /videos/{video_id}/comments"),
            ("Folders", "GET /me/projects"),
            ("Edit a video's details", "PATCH /videos/{video_id}"),
            ("Comment on a video", "POST /videos/{video_id}/comments"),
        ),
    ),
]

EVERYDAY_APIS: list[RestApi] = [*CLIENT_WORK_APIS, *ORDER_APIS, *PERSONAL_APIS]
