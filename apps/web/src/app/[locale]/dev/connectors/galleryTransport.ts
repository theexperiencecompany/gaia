import type {
  ApprovalDecisionRequest,
  ApprovalDecisionResponse,
  ConnectIntegrationResponse,
  InstructionsResponse,
  IntegrationSuccessResponse,
  IntegrationToolsResponse,
  MyIntegrationItem,
  MyIntegrationsResponse,
} from "@shared/api/generated";
import type { FixtureReply, FixtureRequest } from "@/lib/api/fixtureTransport";

import {
  ACCOUNT_NAMES,
  accountsFor,
  draftedConnector,
  GITHUB_CLI,
  PENDING_KEY_MARKER,
  REFUSED_KEY_MARKER,
  RESEND,
  STRIPE_SDK,
} from "./fixtures";

const CATALOG: MyIntegrationItem[] = [
  RESEND,
  GITHUB_CLI,
  STRIPE_SDK,
  draftedConnector(null),
];

interface Route {
  method: string;
  pattern: RegExp;
  reply: (id: string, body: unknown) => FixtureReply;
}

const respond = (data: unknown): FixtureReply => ({ kind: "respond", data });

function connectorNamed(id: string): MyIntegrationItem {
  const integration = CATALOG.find((item) => item.id === id);
  if (!integration?.connector) {
    throw new Error(`The connector gallery has no fixture for ${id}`);
  }
  return integration;
}

/** One string field of a JSON request body, empty when absent. */
function bodyField(body: unknown, field: string): string {
  if (typeof body !== "object" || body === null) return "";
  const value: unknown = Reflect.get(body, field);
  return typeof value === "string" ? value : "";
}

/** The connect endpoint's answer for a key, worded as connectors/connect.py words it. */
function connectReply(id: string, body: unknown): FixtureReply {
  const integration = connectorNamed(id);
  const connector = integration.connector;
  const token = bodyField(body, "bearer_token");
  if (token.includes(PENDING_KEY_MARKER)) return { kind: "hang" };
  const base = {
    integrationId: id,
    name: integration.name,
    message: null,
    redirectUrl: null,
    toolsCount: null,
  };
  let reply: ConnectIntegrationResponse;
  if (!token.trim()) {
    reply = {
      ...base,
      status: "error",
      accountLabel: null,
      error: "Paste the key to connect",
    };
  } else if (token.includes(REFUSED_KEY_MARKER) && connector) {
    const where = connector.tokenUrl ? ` from ${connector.tokenUrl}` : "";
    reply = {
      ...base,
      status: "error",
      accountLabel: null,
      error: `${integration.name} refused this ${connector.keyLabel}. Copy the whole key${where} and check it hasn't expired or been revoked.`,
    };
  } else {
    reply = {
      ...base,
      status: "connected",
      accountLabel: ACCOUNT_NAMES[id] ?? null,
      error: null,
    };
  }
  return respond(reply);
}

function decisionReply(_id: string, body: unknown): FixtureReply {
  const decision: ApprovalDecisionRequest["decision"] =
    bodyField(body, "decision") === "approve" ? "approve" : "deny";
  const reply: ApprovalDecisionResponse = {
    success: true,
    outcome: decision === "approve" ? "approved" : "denied",
    action: null,
  };
  return respond(reply);
}

const ROUTES: Route[] = [
  {
    method: "GET",
    pattern: /^\/api\/v1\/integrations\/me$/,
    reply: () => {
      const reply: MyIntegrationsResponse = {
        integrations: CATALOG,
        total: CATALOG.length,
      };
      return respond(reply);
    },
  },
  {
    method: "GET",
    pattern: /^\/api\/v1\/integrations\/([^/]+)\/accounts$/,
    reply: (id) => respond(accountsFor(id)),
  },
  {
    method: "GET",
    pattern: /^\/api\/v1\/integrations\/([^/]+)\/tools$/,
    reply: (id) => {
      const reply: IntegrationToolsResponse = {
        integrationId: id,
        tools: [],
        count: 0,
      };
      return respond(reply);
    },
  },
  {
    method: "POST",
    pattern: /^\/api\/v1\/integrations\/connect\/([^/]+)$/,
    reply: connectReply,
  },
  {
    method: "DELETE",
    pattern: /^\/api\/v1\/integrations\/([^/]+)$/,
    reply: (id) => {
      const reply: IntegrationSuccessResponse = {
        integrationId: id,
        message: "Disconnected",
        status: "success",
      };
      return respond(reply);
    },
  },
  {
    method: "GET",
    pattern: /^\/api\/v1\/instructions\/([^/]+)$/,
    reply: (scope) => {
      const reply: InstructionsResponse = {
        scope,
        content: "",
        revision: 0,
        updated_at: null,
        updated_by: null,
      };
      return respond(reply);
    },
  },
  {
    method: "POST",
    pattern: /^\/api\/v1\/approvals\/([^/]+)\/decision$/,
    reply: decisionReply,
  },
];

/** Answer the connector surfaces' calls from fixtures; reads pass through, unknown writes fail loud. */
export function answerGalleryRequest({
  method,
  path,
  body,
}: FixtureRequest): FixtureReply {
  for (const route of ROUTES) {
    const match = route.method === method ? route.pattern.exec(path) : null;
    if (match) return route.reply(match[1] ?? "", body);
  }
  if (method === "GET") return { kind: "passthrough" };
  return {
    kind: "reject",
    message: `The connector gallery does not send ${method} ${path}`,
  };
}
