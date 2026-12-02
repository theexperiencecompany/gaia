import type {
  ApprovalRequestEntryData,
  IntegrationAccountsResponse,
  IntegrationConnectionState,
  IntegrationToolsResponse,
  MyIntegrationItem,
  ToolCallsDataEntryData,
} from "@shared/api/generated";

/** A key whose connect never answers, so the card stays on "Verifying…". */
export const PENDING_KEY_MARKER = "pending";
/** A key the service refuses, so the card shows the API's failure copy. */
export const REFUSED_KEY_MARKER = "revoked";

/** The state the server sends with a connector in each status (a saved, unconnected one reads as never connected). */
const CONNECTOR_STATE: Record<
  MyIntegrationItem["status"],
  IntegrationConnectionState
> = {
  connected: "connected",
  expired: "expired",
  created: "disconnected",
  not_connected: "disconnected",
};

const CONNECTOR_DEFAULTS = {
  category: "developer",
  managedBy: "connector",
  requiresAuth: true,
  authType: "bearer",
  available: true,
  status: "not_connected",
  connectionState: "disconnected",
  disconnectRemoves: false,
  toolCount: 1,
} as const satisfies Partial<MyIntegrationItem>;

/** A connector as the server sends it: its ways to connect are its card's. */
function connectorItem(
  item: Omit<MyIntegrationItem, "connectMethods">,
): MyIntegrationItem {
  return { ...item, connectMethods: item.connector?.methods ?? [] };
}

export const RESEND: MyIntegrationItem = connectorItem({
  ...CONNECTOR_DEFAULTS,
  id: "resend",
  name: "Resend",
  description:
    "Resend is an email API for developers. GAIA can send email, and manage your sending domains, audiences and contacts.",
  source: "platform",
  iconUrl: "https://www.google.com/s2/favicons?domain=resend.com&sz=256",
  connector: {
    capability:
      "Send email and manage domains, audiences and contacts with Resend",
    allowedHosts: ["api.resend.com"],
    methods: [
      {
        kind: "key",
        fields: [{ name: "api_key", label: "Resend API key" }],
        tokenUrl: "https://resend.com/api-keys",
      },
    ],
  },
});

export const GITHUB_CLI: MyIntegrationItem = connectorItem({
  ...CONNECTOR_DEFAULTS,
  id: "github-cli",
  name: "GitHub CLI",
  description:
    "GitHub's own command line tool. GAIA can read repositories, issues, pull requests, Actions runs and releases, and call any GitHub API endpoint.",
  source: "platform",
  iconUrl: "https://www.google.com/s2/favicons?domain=github.com&sz=256",
  connector: {
    capability:
      "Read and manage your GitHub repositories, pull requests and Actions",
    allowedHosts: ["api.github.com", "github.com", "uploads.github.com"],
    methods: [
      {
        kind: "cli_login",
        command:
          "gh auth login --web --hostname github.com --git-protocol https --skip-ssh-key",
      },
      {
        kind: "key",
        fields: [{ name: "token", label: "personal access token" }],
        tokenUrl: "https://github.com/settings/tokens",
      },
    ],
  },
});

export const STRIPE_SDK: MyIntegrationItem = connectorItem({
  ...CONNECTOR_DEFAULTS,
  id: "stripe-sdk",
  name: "Stripe Python SDK",
  description:
    "Stripe's official Python SDK for payments, customers and subscriptions. GAIA can run Python scripts that read and manage your Stripe account through the SDK.",
  source: "platform",
  iconUrl: "https://www.google.com/s2/favicons?domain=stripe.com&sz=256",
  connector: {
    capability:
      "Run Python scripts against your Stripe account with the official SDK",
    allowedHosts: ["api.stripe.com", "files.stripe.com"],
    methods: [
      {
        kind: "key",
        fields: [{ name: "token", label: "Secret key" }],
        tokenUrl: "https://dashboard.stripe.com/apikeys",
      },
    ],
  },
});

/** A connector the agent drafted in chat: the user's own, not yet verified. */
export function draftedConnector(ownerId: string | null): MyIntegrationItem {
  return connectorItem({
    ...CONNECTOR_DEFAULTS,
    id: "5b0f4c1e-9a7d-4c2e-8f31-2d6a9e0b7c44",
    name: "Plausible Analytics",
    description:
      "Plausible is privacy-friendly web analytics. GAIA can read visitors, pageviews, sources and goals for your sites.",
    source: "custom",
    status: "created",
    connectionState: CONNECTOR_STATE.created,
    createdBy: ownerId,
    isPublic: false,
    iconUrl: "https://www.google.com/s2/favicons?domain=plausible.io&sz=256",
    connector: {
      capability: "Read visitors, pageviews and goals for your Plausible sites",
      allowedHosts: ["plausible.io"],
      methods: [
        {
          kind: "key",
          fields: [{ name: "api_key", label: "Plausible API key" }],
          tokenUrl: "https://plausible.io/settings/api-keys",
        },
      ],
      installs: [],
    },
  });
}

/** A connector another user published and then withdrew: whoever connected keeps the copy they approved. */
export function withdrawnConnector(
  status: MyIntegrationItem["status"],
): MyIntegrationItem {
  return {
    ...withStatus(draftedConnector("another-publisher"), status),
    id: "3d8b2f61-7c4e-4a90-b5d2-6e1f0a9c8b57",
    name: "Cal.com",
    description:
      "Cal.com is open scheduling. GAIA can read your bookings and event types.",
    iconUrl: "https://www.google.com/s2/favicons?domain=cal.com&sz=256",
    noLongerPublished: true,
    disconnectRemoves: true,
  };
}

/** A key method of several fields: two secrets and a plain region, as the AWS CLI reads them. */
export const AWS_CLI: MyIntegrationItem = connectorItem({
  ...CONNECTOR_DEFAULTS,
  id: "aws-cli",
  name: "AWS CLI",
  description:
    "Amazon's command line tool. GAIA can look into and manage your AWS resources across services and regions.",
  source: "platform",
  iconUrl: "https://www.google.com/s2/favicons?domain=aws.amazon.com&sz=256",
  connector: {
    capability: "Look into and manage your AWS resources",
    allowedHosts: [
      "*.amazonaws.com",
      "sts.amazonaws.com",
      "s3.us-east-1.amazonaws.com",
      "ec2.eu-west-1.amazonaws.com",
      "lambda.ap-south-1.amazonaws.com",
      "logs.us-west-2.amazonaws.com",
      "cloudformation.eu-central-1.amazonaws.com",
      "iam.amazonaws.com",
      "ce.us-east-1.amazonaws.com",
      "monitoring.sa-east-1.amazonaws.com",
    ],
    methods: [
      {
        kind: "key",
        fields: [
          {
            name: "access_key_id",
            label: "Access key ID",
            input: "secret",
            placeholder: "AKIA...",
          },
          {
            name: "secret_access_key",
            label: "Secret access key",
            input: "secret",
          },
          {
            name: "region",
            label: "Default region",
            input: "text",
            placeholder: "us-east-1",
          },
        ],
        tokenUrl:
          "https://console.aws.amazon.com/iam/home#/security_credentials",
      },
    ],
  },
});

/** A plain value beside a secret: the Account SID shows as typed. */
export const TWILIO: MyIntegrationItem = connectorItem({
  ...CONNECTOR_DEFAULTS,
  id: "twilio",
  name: "Twilio",
  description:
    "Twilio is a communications API. GAIA can send SMS and read your messages, calls and phone numbers.",
  source: "platform",
  iconUrl: "https://www.google.com/s2/favicons?domain=twilio.com&sz=256",
  connector: {
    capability: "Send SMS and read your Twilio messages, calls and numbers",
    allowedHosts: ["api.twilio.com"],
    methods: [
      {
        kind: "key",
        fields: [
          {
            name: "account_sid",
            label: "Account SID",
            input: "text",
            placeholder: "AC...",
          },
          { name: "auth_token", label: "Auth Token", input: "secret" },
        ],
        tokenUrl: "https://console.twilio.com/",
      },
    ],
  },
});

/** A drafted CLI connector whose key is a whole file, pasted or uploaded. */
export function draftedKubectl(ownerId: string | null): MyIntegrationItem {
  return connectorItem({
    ...CONNECTOR_DEFAULTS,
    id: "9c3e7a52-1d4b-4f6a-b8e0-5a2f7c9d1e36",
    name: "kubectl",
    description:
      "The Kubernetes command line tool. GAIA can inspect and manage workloads on your cluster.",
    source: "custom",
    status: "created",
    connectionState: CONNECTOR_STATE.created,
    createdBy: ownerId,
    isPublic: false,
    iconUrl: "https://www.google.com/s2/favicons?domain=kubernetes.io&sz=256",
    connector: {
      capability: "Inspect and manage workloads on your Kubernetes cluster",
      allowedHosts: ["k8s.acme.dev"],
      methods: [
        {
          kind: "key",
          fields: [{ name: "kubeconfig", label: "kubeconfig", input: "file" }],
          tokenUrl: null,
        },
      ],
      command: "kubectl ...",
      installs: ["kubectl 1.31.2"],
    },
  });
}

/** A drafted REST connector for a service the user hosts: their own host is a field of the key. */
export function draftedGitlab(ownerId: string | null): MyIntegrationItem {
  return connectorItem({
    ...CONNECTOR_DEFAULTS,
    id: "5c1f7a52-6f0e-4d5b-9a44-2f6f0c1e7a02",
    name: "GitLab",
    description:
      "GitLab on your own host. GAIA can read and manage your projects, issues and merge requests.",
    source: "custom",
    status: "created",
    connectionState: CONNECTOR_STATE.created,
    createdBy: ownerId,
    isPublic: false,
    iconUrl: "https://www.google.com/s2/favicons?domain=gitlab.com&sz=256",
    connector: {
      capability: "Read and manage projects on your own GitLab",
      allowedHosts: ["gitlab.com"],
      methods: [
        {
          kind: "key",
          fields: [
            {
              name: "host",
              label: "GitLab host",
              input: "text",
              placeholder: "gitlab.mycompany.com",
            },
            { name: "token", label: "Personal access token", input: "secret" },
          ],
          tokenUrl: "https://gitlab.com/-/user_settings/personal_access_tokens",
          hostField: "host",
        },
      ],
    },
  });
}

/** The account each connector names once its key is verified. */
export const ACCOUNT_NAMES: Record<string, string> = {
  resend: "ops@acme.dev",
  "github-cli": "acme-bot",
  "stripe-sdk": "Acme Inc. (live)",
  "5b0f4c1e-9a7d-4c2e-8f31-2d6a9e0b7c44": "acme.dev",
  "aws-cli": "acme-prod (123456789012)",
  twilio: "Acme Support",
  "9c3e7a52-1d4b-4f6a-b8e0-5a2f7c9d1e36": "acme-prod",
  "5c1f7a52-6f0e-4d5b-9a44-2f6f0c1e7a02": "acme-bot",
};

export function accountsFor(
  integrationId: string,
): IntegrationAccountsResponse {
  const displayName = ACCOUNT_NAMES[integrationId];
  return {
    integrationId,
    maxAccounts: 1,
    accounts: displayName
      ? [
          {
            id: `${integrationId}-account`,
            displayName,
            label: displayName,
            nickname: null,
            isPrimary: true,
            status: "connected",
            connectedAt: "2026-11-20T09:12:00Z",
            expiredAt: null,
          },
        ]
      : [],
  };
}

type ConnectorTools = IntegrationToolsResponse["connectorTools"];

const CONNECTOR_TOOLS: Record<string, ConnectorTools> = {
  "github-cli": [
    { name: "api", group: "runs_freely" },
    { name: "repo list", group: "runs_freely" },
    { name: "issue list", group: "runs_freely" },
    {
      name: "pr create --repo acme/a-repository-with-a-very-long-name-that-truncates",
      group: "asks_first",
      approval_key: "connector:github-cli:pr create",
    },
    {
      name: "issue close",
      group: "always_allowed",
      approval_key: "connector:github-cli:issue close",
    },
  ],
  resend: [
    { name: "Read any of your data", group: "runs_freely" },
    {
      name: "POST /emails",
      group: "always_allowed",
      approval_key: "connector:resend:POST /emails",
    },
  ],
  "stripe-sdk": [
    {
      name: "Runs scripts with Stripe",
      group: "asks_first",
    },
  ],
};

/** A connector's tools response as the API builds it; any other integration lists none. */
export function toolsFor(integrationId: string): IntegrationToolsResponse {
  const connectorTools = CONNECTOR_TOOLS[integrationId] ?? [];
  return {
    integrationId,
    tools: [],
    connectorTools,
    count: connectorTools.length,
  };
}

export function withStatus(
  integration: MyIntegrationItem,
  status: MyIntegrationItem["status"],
): MyIntegrationItem {
  return {
    ...integration,
    status,
    connectionState: CONNECTOR_STATE[status],
    expiredAt: status === "expired" ? "2026-11-26T18:40:00Z" : null,
  };
}

// The bodies a real call carries; the descriptions are what describe_call returns for them.
const LAUNCH_EMAIL = JSON.stringify({
  from: "ops@acme.dev",
  to: ["team@acme.dev"],
  subject: "Launch",
  html: "<p>We ship on Monday.</p>",
});
const REFUND_SCRIPT =
  "import stripe\nfor r in stripe.Refund.list(limit=5): print(r.id)";

function connectorApproval(
  overrides: Partial<ApprovalRequestEntryData>,
): ApprovalRequestEntryData {
  return {
    approval_id: "gallery-approval-rest",
    tool_call_id: "gallery-call-rest",
    gated_tool_name: "run_connector",
    integration_name: "Resend",
    status: "waiting",
    asked_at: new Date().toISOString(),
    auto_reason: null,
    feedback: null,
    outcome: null,
    always_asks: false,
    args_preview: {
      connector_id: "resend",
      argv: ["POST", "/emails", "--json", LAUNCH_EMAIL],
    },
    description: {
      action: "Send an email with Resend",
      headline: "Send an email with Resend",
      question: "OK to send an email with Resend?",
      confirm: "go ahead",
      details: [
        { label: "From", value: "ops@acme.dev", expandable: false },
        { label: "To", value: "team@acme.dev", expandable: false },
        { label: "Subject", value: "Launch", expandable: false },
        {
          label: "Message",
          value: "<p>We ship on Monday.</p>",
          expandable: true,
        },
        {
          label: "Command",
          value: `POST /emails --json ${LAUNCH_EMAIL}`,
          expandable: true,
          code: true,
        },
      ],
      covers_call: true,
    },
    ...overrides,
  };
}

export const REST_WRITE_APPROVAL = connectorApproval({});

export const SDK_SCRIPT_APPROVAL = connectorApproval({
  approval_id: "gallery-approval-sdk",
  tool_call_id: "gallery-call-sdk",
  integration_name: "Stripe Python SDK",
  always_asks: true,
  args_preview: {
    connector_id: "stripe-sdk",
    argv: ["-c", REFUND_SCRIPT],
  },
  description: {
    action: "Run a script with Stripe Python SDK",
    headline: "Run a script with Stripe Python SDK",
    question: "OK to run a script with Stripe Python SDK?",
    confirm: "go ahead",
    details: [
      { label: "Script", value: REFUND_SCRIPT, expandable: true, code: true },
    ],
    covers_call: true,
  },
});

export const RUN_CONNECTOR_CALL: ToolCallsDataEntryData = {
  tool_name: "run_connector",
  tool_category: "resend",
  integration_name: "Resend",
  icon_url: RESEND.iconUrl ?? null,
  tool_call_id: "gallery-call-rest",
  message: "Running emails send on Resend",
  show_category: true,
  inputs: REST_WRITE_APPROVAL.args_preview,
  output: '{"id":"4ef9a417-02e9-4d39-ad75-9611e0fcc33c"}',
};
