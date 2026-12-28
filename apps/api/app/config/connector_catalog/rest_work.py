"""Catalog connectors for everyday work: sites and forms, time, reading and design, and watching what runs, each a REST API.

Every verify path was checked against the live provider to refuse a key it never issued.
"""

from app.config.connector_catalog.row import RestApi, basic_key, bearer_key, header_key
from app.constants.integrations import IntegrationCategory
from app.models.connector_auth import AuthKind, CredentialField, FieldInput, KeyAuth

CONTENT_AND_TIME_APIS: list[RestApi] = [
    RestApi(
        id="webflow",
        name="Webflow",
        category=IntegrationCategory.DESIGN,
        domain="webflow.com",
        capability="Read and update your Webflow sites, CMS items and form submissions",
        base_url="https://api.webflow.com/v2",
        auth=bearer_key(
            "site API token",
            "https://developers.webflow.com/data/reference/authentication/site-token",
        ),
        # A site token belongs to one site, so its first site is the account.
        verify="/sites",
        identity="sites.0.displayName",
        guidance=(
            "Endpoints: GET /sites, GET /sites/{id}/collections, GET /collections/{id}/items, "
            "POST /collections/{id}/items {fieldData}, PATCH /collections/{id}/items/{id}, POST "
            "/collections/{id}/items/publish {itemIds}, GET /sites/{id}/forms. Publishing goes "
            "live at once."
        ),
        actions=(
            ("Sites", "GET /sites"),
            ("Collections", "GET /sites/{id}/collections"),
            ("Collection items", "GET /collections/{id}/items"),
            ("Add a collection item", "POST /collections/{id}/items"),
            ("Update a collection item", "PATCH /collections/{id}/items/{id}"),
            ("Publish collection items", "POST /collections/{id}/items/publish"),
            ("Forms", "GET /sites/{id}/forms"),
        ),
    ),
    RestApi(
        id="typeform",
        name="Typeform",
        category=IntegrationCategory.MARKETING,
        domain="typeform.com",
        capability="Read your Typeform forms and responses, and create forms",
        base_url="https://api.typeform.com",
        auth=bearer_key("personal token", "https://admin.typeform.com/user/tokens"),
        verify="/me",
        identity="email",
        guidance=(
            "Endpoints: GET /forms with search, GET /forms/{id}, GET /forms/{id}/responses with "
            "page_size, since and before, GET /insights/{id}/summary, POST /forms {title, "
            "fields}. An EU workspace lives on another host this connector does not reach."
        ),
        actions=(
            ("Forms", "GET /forms"),
            ("Form answers", "GET /forms/{id}/responses"),
            ("Form statistics", "GET /insights/{id}/summary"),
            ("Create a form", "POST /forms"),
        ),
    ),
    RestApi(
        id="tally",
        name="Tally",
        category=IntegrationCategory.MARKETING,
        domain="tally.so",
        capability="Read your Tally forms and their submissions",
        base_url="https://api.tally.so",
        auth=bearer_key("API key", "https://tally.so/settings/api-keys"),
        verify="/users/me",
        identity="email",
        guidance=(
            "Endpoints: GET /forms, GET /forms/{id}, GET /forms/{id}/questions, GET "
            "/forms/{id}/submissions with page and filter=completed, GET /workspaces."
        ),
        actions=(
            ("Forms", "GET /forms"),
            ("Form questions", "GET /forms/{id}/questions"),
            ("Form answers", "GET /forms/{id}/submissions"),
            ("Workspaces", "GET /workspaces"),
        ),
    ),
    RestApi(
        id="toggl",
        name="Toggl Track",
        category=IntegrationCategory.TASKS,
        domain="toggl.com",
        capability="Read your Toggl time entries and projects, and start or stop timers",
        base_url="https://api.track.toggl.com/api/v9",
        auth=basic_key(
            "API token",
            "https://track.toggl.com/profile",
            password="api_token",  # nosec B106 -- the fixed word Toggl wants, not a credential
        ),
        verify="/me",
        identity="email",
        guidance=(
            "Endpoints: GET /me for default_workspace_id, GET /me/time_entries with start_date "
            "and end_date, GET /me/time_entries/current, POST /workspaces/{id}/time_entries "
            "{workspace_id, start, duration: -1, created_with: gaia, description}, PATCH "
            "/workspaces/{id}/time_entries/{id}/stop, GET /me/projects."
        ),
        actions=(
            ("Your account", "GET /me"),
            ("Time entries", "GET /me/time_entries"),
            ("Log time", "POST /workspaces/{id}/time_entries"),
            ("Stop the running timer", "PATCH /workspaces/{id}/time_entries/{id}/stop"),
            ("Projects", "GET /me/projects"),
        ),
    ),
    RestApi(
        id="harvest",
        name="Harvest",
        category=IntegrationCategory.TASKS,
        domain="getharvest.com",
        capability="Read and log your Harvest time, projects and invoices",
        base_url="https://api.harvestapp.com/v2",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(
                    name="account_id",
                    label="Account ID",
                    input=FieldInput.TEXT,
                    placeholder="1234567",
                ),
                CredentialField(name="api_key", label="personal access token"),
            ],
            headers={"Authorization": "Bearer {api_key}", "Harvest-Account-Id": "{account_id}"},
            token_url="https://id.getharvest.com/developers",  # nosec B106 -- a page URL, not a key
        ),
        verify="/users/me",
        identity="email",
        guidance=(
            "Endpoints: GET /time_entries with from and to, POST /time_entries {project_id, "
            "task_id, spent_date, hours, notes}, GET /users/me/project_assignments, GET "
            "/projects, GET /clients, GET /invoices, GET /reports/time/projects with from and to."
        ),
        actions=(
            ("Time entries", "GET /time_entries"),
            ("Log time", "POST /time_entries"),
            ("Your projects", "GET /users/me/project_assignments"),
            ("All projects", "GET /projects"),
            ("Clients", "GET /clients"),
            ("Invoices", "GET /invoices"),
            ("Time per project", "GET /reports/time/projects"),
        ),
    ),
    RestApi(
        id="clockify",
        name="Clockify",
        category=IntegrationCategory.TASKS,
        domain="clockify.me",
        capability="Read and log your Clockify time entries and projects",
        base_url="https://api.clockify.me/api/v1",
        auth=header_key("X-Api-Key", "API key", "https://app.clockify.me/manage-api-keys"),
        verify="/user",
        identity="email",
        guidance=(
            "GET /user gives your id and activeWorkspace. Endpoints: GET "
            "/workspaces/{id}/user/{id}/time-entries with start and end, POST "
            "/workspaces/{id}/time-entries {start, end, description, projectId}, GET "
            "/workspaces/{id}/projects, GET /workspaces/{id}/clients. Times are UTC ISO 8601."
        ),
        actions=(
            ("Your account", "GET /user"),
            ("Time entries", "GET /workspaces/{id}/user/{id}/time-entries"),
            ("Log time", "POST /workspaces/{id}/time-entries"),
            ("Projects", "GET /workspaces/{id}/projects"),
            ("Clients", "GET /workspaces/{id}/clients"),
        ),
    ),
    RestApi(
        id="readwise",
        name="Readwise",
        category=IntegrationCategory.FILES_NOTES,
        domain="readwise.io",
        capability="Read your Readwise highlights and Reader library, and save articles",
        base_url="https://readwise.io/api",
        auth=header_key(
            "Authorization", "access token", "https://readwise.io/access_token", "Token {api_key}"
        ),
        verify="/v2/highlights/",
        verify_query="page_size=1",
        guidance=(
            "Endpoints: GET /v2/export/ with updatedAfter for highlights by book, GET "
            "/v2/highlights/, GET /v2/books/, GET /v3/list/ with location=new for Reader "
            "documents, POST /v3/save/ {url, tags}, POST /v2/highlights/ {highlights: [{text}]}."
        ),
        actions=(
            ("Highlights", "GET /v2/highlights/"),
            ("Books", "GET /v2/books/"),
            ("Saved articles", "GET /v3/list/"),
            ("All your highlights at once", "GET /v2/export/"),
            ("Save an article", "POST /v3/save/"),
            ("Add a highlight", "POST /v2/highlights/"),
        ),
    ),
    RestApi(
        id="raindrop",
        name="Raindrop",
        category=IntegrationCategory.FILES_NOTES,
        domain="raindrop.io",
        capability="Search, save and organise your Raindrop bookmarks",
        base_url="https://api.raindrop.io/rest/v1",
        auth=bearer_key("test token", "https://app.raindrop.io/settings/integrations"),
        verify="/user",
        identity="user.email",
        guidance=(
            "Create an app in Settings, Integrations and copy its test token. Endpoints: GET "
            "/raindrops/0 with search for every bookmark, GET /raindrops/{collectionId}, GET "
            "/collections, POST /raindrop {link, tags, collection: {$id}}, PUT /raindrop/{id}, "
            "GET /tags."
        ),
        actions=(
            ("Bookmarks", "GET /raindrops/0"),
            ("Collections", "GET /collections"),
            ("Save a bookmark", "POST /raindrop"),
            ("Edit a bookmark", "PUT /raindrop/{id}"),
            ("Tags", "GET /tags"),
        ),
    ),
    RestApi(
        id="fathom",
        name="Fathom",
        category=IntegrationCategory.FILES_NOTES,
        domain="fathom.ai",
        capability="Read your Fathom meetings, summaries, transcripts and action items",
        base_url="https://api.fathom.ai/external/v1",
        auth=header_key("X-Api-Key", "API key", "https://fathom.video/customize#api-access-header"),
        verify="/meetings",
        guidance=(
            "Endpoints: GET /meetings with created_after, include_action_items=true and "
            "include_summary=true, GET /recordings/{id}/summary, GET /recordings/{id}/transcript, "
            "GET /teams, GET /team_members. Lists page with cursor from next_cursor."
        ),
        actions=(
            ("Meetings", "GET /meetings"),
            ("Meeting summaries", "GET /recordings/{id}/summary"),
            ("Meeting transcripts", "GET /recordings/{id}/transcript"),
            ("Teams", "GET /teams"),
            ("Team members", "GET /team_members"),
        ),
    ),
    RestApi(
        id="figma",
        name="Figma",
        category=IntegrationCategory.DESIGN,
        domain="figma.com",
        capability="Read your Figma files and comments, and post comments",
        base_url="https://api.figma.com/v1",
        auth=header_key(
            "X-Figma-Token",
            "personal access token",
            "https://www.figma.com/settings",
        ),
        verify="/me",
        identity="email",
        guidance=(
            "The file key is in the file's URL. Endpoints: GET /files/{key} with depth=1 (whole "
            "files are huge), GET /files/{key}/nodes with ids, GET /images/{key} with ids and "
            "format=png, GET /files/{key}/comments, POST /files/{key}/comments {message}, GET "
            "/files/{key}/versions."
        ),
        actions=(
            ("Files", "GET /files/{key}"),
            ("Parts of a design", "GET /files/{key}/nodes"),
            ("Exported images", "GET /images/{key}"),
            ("File comments", "GET /files/{key}/comments"),
            ("Comment on a file", "POST /files/{key}/comments"),
            ("File versions", "GET /files/{key}/versions"),
        ),
    ),
    RestApi(
        id="coda",
        name="Coda",
        category=IntegrationCategory.FILES_NOTES,
        domain="coda.io",
        capability="Read your Coda docs and tables, and add or update rows",
        base_url="https://coda.io/apis/v1",
        auth=bearer_key("API token", "https://coda.io/account"),
        verify="/whoami",
        identity="loginId",
        guidance=(
            "Endpoints: GET /docs with query, GET /docs/{id}/pages, GET /docs/{id}/tables, GET "
            "/docs/{id}/tables/{id}/columns, GET /docs/{id}/tables/{id}/rows with "
            "useColumnNames=true, POST /docs/{id}/tables/{id}/rows {rows: [{cells: [{column, "
            "value}]}]}. Lists page with limit and pageToken."
        ),
        actions=(
            ("Docs", "GET /docs"),
            ("Pages", "GET /docs/{id}/pages"),
            ("Tables", "GET /docs/{id}/tables"),
            ("Table columns", "GET /docs/{id}/tables/{id}/columns"),
            ("Table rows", "GET /docs/{id}/tables/{id}/rows"),
            ("Add rows to a table", "POST /docs/{id}/tables/{id}/rows"),
        ),
    ),
]

OPERATIONS_APIS: list[RestApi] = [
    RestApi(
        id="shortcut",
        name="Shortcut",
        category=IntegrationCategory.TASKS,
        domain="shortcut.com",
        capability="Read and update your Shortcut stories, epics and iterations",
        base_url="https://api.app.shortcut.com/api/v3",
        auth=header_key(
            "Shortcut-Token",
            "API token",
            "https://app.shortcut.com/settings/account/api-tokens",
        ),
        verify="/member",
        identity="name",
        guidance=(
            "Endpoints: GET /search/stories with query=owner:me is:started, GET /stories/{id}, "
            "POST /stories {name, workflow_state_id}, PUT /stories/{id}, GET /workflows, GET "
            "/epics, GET /iterations, POST /stories/{id}/comments {text}."
        ),
        actions=(
            ("Stories", "GET /search/stories"),
            ("Create a story", "POST /stories"),
            ("Update a story", "PUT /stories/{id}"),
            ("Workflows", "GET /workflows"),
            ("Epics", "GET /epics"),
            ("Iterations", "GET /iterations"),
            ("Comment on a story", "POST /stories/{id}/comments"),
        ),
    ),
    RestApi(
        id="circleci",
        name="CircleCI",
        domain="circleci.com",
        capability="Read your CircleCI pipelines, workflows and flaky tests, and trigger runs",
        base_url="https://circleci.com/api/v2",
        auth=header_key(
            "Circle-Token",
            "personal API token",
            "https://app.circleci.com/settings/user/tokens",
        ),
        verify="/me",
        identity="login",
        guidance=(
            "A project slug is gh/ORG/REPO. Endpoints: GET /me/collaborations, GET "
            "/project/{slug}/pipeline, GET /pipeline/{id}/workflow, GET /workflow/{id}/job, GET "
            "/insights/{slug}/flaky-tests, POST /project/{slug}/pipeline {branch}, POST "
            "/workflow/{id}/rerun {from_failed: true}."
        ),
        actions=(
            ("Your organizations", "GET /me/collaborations"),
            ("Project pipelines", "GET /project/{slug}/pipeline"),
            ("Pipeline workflows", "GET /pipeline/{id}/workflow"),
            ("Workflow jobs", "GET /workflow/{id}/job"),
            ("Flaky tests", "GET /insights/{slug}/flaky-tests"),
            ("Start a pipeline", "POST /project/{slug}/pipeline"),
            ("Re-run a workflow", "POST /workflow/{id}/rerun"),
        ),
    ),
    RestApi(
        id="netlify",
        name="Netlify",
        domain="netlify.com",
        capability="Read your Netlify sites, deploys and form submissions, and trigger builds",
        base_url="https://api.netlify.com/api/v1",
        auth=bearer_key(
            "personal access token",
            "https://app.netlify.com/user/applications#personal-access-tokens",
        ),
        verify="/user",
        identity="email",
        guidance=(
            "Endpoints: GET /sites, GET /sites/{id}/deploys, GET /deploys/{id}, POST "
            "/sites/{id}/builds {}, POST /sites/{id}/deploys/{id}/restore to roll back, GET "
            "/sites/{id}/forms, GET /sites/{id}/submissions. Lists page with page and per_page."
        ),
        actions=(
            ("Sites", "GET /sites"),
            ("Deploys", "GET /sites/{id}/deploys"),
            ("Deploy details", "GET /deploys/{id}"),
            ("Rebuild a site", "POST /sites/{id}/builds"),
            ("Go back to an earlier deploy", "POST /sites/{id}/deploys/{id}/restore"),
            ("Forms", "GET /sites/{id}/forms"),
            ("Form submissions", "GET /sites/{id}/submissions"),
        ),
    ),
    RestApi(
        id="pagerduty",
        name="PagerDuty",
        domain="pagerduty.com",
        capability="Read PagerDuty incidents and who is on call, and acknowledge incidents",
        base_url="https://api.pagerduty.com",
        auth=header_key(
            "Authorization",
            "API key",
            "https://support.pagerduty.com/main/docs/api-access-keys",
            "Token token={api_key}",
        ),
        # /users/me refuses an account key, so the call that takes both names no one.
        verify="/abilities",
        guidance=(
            "Endpoints: GET /incidents with statuses[]=triggered, GET /incidents/{id}/log_entries, "
            "GET /oncalls, GET /services, GET /schedules, PUT /incidents/{id} {incident: {type: "
            "incident_reference, status: acknowledged}} with --header From:<your email>."
        ),
        actions=(
            ("Incidents", "GET /incidents"),
            ("Incident log entries", "GET /incidents/{id}/log_entries"),
            ("On-call shifts", "GET /oncalls"),
            ("Services", "GET /services"),
            ("Schedules", "GET /schedules"),
            ("Acknowledge or resolve an incident", "PUT /incidents/{id}"),
        ),
    ),
    RestApi(
        id="datadog",
        name="Datadog",
        domain="datadoghq.com",
        capability="Read your Datadog monitors, logs, metrics and dashboards",
        base_url="https://{host}/api",
        auth=KeyAuth(
            kind=AuthKind.KEY,
            fields=[
                CredentialField(
                    name="host",
                    label="API host for your site",
                    input=FieldInput.TEXT,
                    placeholder="api.datadoghq.com",
                ),
                CredentialField(name="api_key", label="API key"),
                CredentialField(name="application_key", label="Application key"),
            ],
            headers={"DD-API-KEY": "{api_key}", "DD-APPLICATION-KEY": "{application_key}"},
            host_field="host",
            token_url="https://app.datadoghq.com/organization-settings/application-keys",  # nosec B106 -- a page URL, not a key
        ),
        verify="/v2/current_user",
        identity="data.attributes.email",
        allowed_host="api.datadoghq.com",
        guidance=(
            "Endpoints: GET /v1/monitor with group_states=alert, GET /v2/logs/events with "
            "filter[query] and filter[from]=now-1h, GET /v1/query with from, to and query, GET "
            "/v1/dashboard, GET /v2/incidents, POST /v1/monitor/{id}/mute."
        ),
        actions=(
            ("Monitors", "GET /v1/monitor"),
            ("Logs", "GET /v2/logs/events"),
            ("Metrics", "GET /v1/query"),
            ("Dashboards", "GET /v1/dashboard"),
            ("Incidents", "GET /v2/incidents"),
            ("Mute a monitor", "POST /v1/monitor/{id}/mute"),
        ),
    ),
    RestApi(
        id="better-stack",
        name="Better Stack",
        domain="betterstack.com",
        capability="Read your Better Stack monitors, incidents and on-call calendar",
        base_url="https://uptime.betterstack.com/api",
        auth=bearer_key(
            "Uptime API token",
            "https://betterstack.com/docs/uptime/api/getting-started-with-uptime-api/",
        ),
        verify="/v2/monitors",
        verify_query="per_page=10",
        guidance=(
            "Endpoints: GET /v2/monitors, GET /v2/monitors/{id}/sla, GET /v3/incidents with from "
            "and to, POST /v3/incidents/{id}/acknowledge {}, POST /v2/monitors {url, "
            "monitor_type}, GET /v2/heartbeats, GET /v2/on-calls."
        ),
        actions=(
            ("Monitors", "GET /v2/monitors"),
            ("Uptime", "GET /v2/monitors/{id}/sla"),
            ("Incidents", "GET /v3/incidents"),
            ("Acknowledge an incident", "POST /v3/incidents/{id}/acknowledge"),
            ("Create a monitor", "POST /v2/monitors"),
            ("Cron and heartbeat checks", "GET /v2/heartbeats"),
            ("On-call calendar", "GET /v2/on-calls"),
        ),
    ),
    RestApi(
        id="uptimerobot",
        name="UptimeRobot",
        domain="uptimerobot.com",
        capability="Read your UptimeRobot monitors and incidents, and pause monitors",
        base_url="https://api.uptimerobot.com/v3",
        auth=bearer_key("main API key", "https://dashboard.uptimerobot.com/integrations"),
        verify="/user/me",
        identity="email",
        guidance=(
            "Endpoints: GET /monitors, GET /monitors/{id}, GET /incidents, POST /monitors "
            "{friendlyName, url, type, interval}, POST /monitors/{id}/pause, POST "
            "/monitors/{id}/start."
        ),
        actions=(
            ("Monitors", "GET /monitors"),
            ("Incidents", "GET /incidents"),
            ("Create a monitor", "POST /monitors"),
            ("Pause a monitor", "POST /monitors/{id}/pause"),
            ("Resume a monitor", "POST /monitors/{id}/start"),
        ),
    ),
    RestApi(
        id="tailscale",
        name="Tailscale",
        domain="tailscale.com",
        capability="Read your Tailscale devices and policy, and manage devices",
        base_url="https://api.tailscale.com/api/v2",
        auth=bearer_key("API access token", "https://login.tailscale.com/admin/settings/keys"),
        verify="/tailnet/-/devices",
        guidance=(
            "A dash names the token's own tailnet. Endpoints: GET /tailnet/-/devices, GET "
            "/device/{id}, GET /tailnet/-/acl, GET /tailnet/-/users, GET /tailnet/-/dns/nameservers, "
            "POST /device/{id}/authorized {authorized: true}, DELETE /device/{id}."
        ),
        actions=(
            ("Devices", "GET /tailnet/-/devices"),
            ("Device details", "GET /device/{id}"),
            ("Access rules", "GET /tailnet/-/acl"),
            ("Users", "GET /tailnet/-/users"),
            ("DNS nameservers", "GET /tailnet/-/dns/nameservers"),
            ("Authorize a device", "POST /device/{id}/authorized"),
            ("Remove a device", "DELETE /device/{id}"),
        ),
    ),
    RestApi(
        id="replicate",
        name="Replicate",
        category=IntegrationCategory.AI_ML,
        domain="replicate.com",
        capability="Run models on Replicate and read your predictions",
        base_url="https://api.replicate.com/v1",
        auth=bearer_key("API token", "https://replicate.com/account/api-tokens"),
        verify="/account",
        identity="username",
        guidance=(
            "Endpoints: GET /search with query, GET /models/{owner}/{name}, POST "
            "/models/{owner}/{name}/predictions {input}, GET /predictions/{id}, GET /predictions, "
            "POST /predictions/{id}/cancel {}, GET /deployments. A prediction costs money and "
            "runs on: poll its id until status is succeeded."
        ),
        actions=(
            ("Find a model", "GET /search"),
            ("Model details", "GET /models/{owner}/{name}"),
            ("Past runs", "GET /predictions"),
            ("Deployments", "GET /deployments"),
            ("Run a model", "POST /models/{owner}/{name}/predictions"),
            ("Stop a run", "POST /predictions/{id}/cancel"),
        ),
    ),
    RestApi(
        id="hugging-face",
        name="Hugging Face",
        category=IntegrationCategory.AI_ML,
        domain="huggingface.co",
        capability="Search Hugging Face models and datasets, and manage your repositories",
        base_url="https://huggingface.co/api",
        auth=bearer_key("access token", "https://huggingface.co/settings/tokens"),
        verify="/whoami-v2",
        identity="name",
        guidance=(
            "Endpoints: GET /models with search, author, sort=downloads and limit, GET "
            "/models/{owner}/{name}, GET /datasets, GET /spaces, GET "
            "/models/{owner}/{name}/discussions, POST /repos/create {name, type, private}."
        ),
        actions=(
            ("Models", "GET /models"),
            ("Datasets", "GET /datasets"),
            ("Spaces", "GET /spaces"),
            ("Discussions", "GET /models/{owner}/{name}/discussions"),
            ("Create a repository", "POST /repos/create"),
        ),
    ),
]

WORK_APIS: list[RestApi] = [*CONTENT_AND_TIME_APIS, *OPERATIONS_APIS]
