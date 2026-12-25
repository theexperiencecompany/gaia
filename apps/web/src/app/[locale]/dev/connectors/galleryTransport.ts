import type {
  ApprovalDecisionRequest,
  ApprovalDecisionResponse,
  ConnectIntegrationResponse,
  InstructionsResponse,
  IntegrationSuccessResponse,
  MyIntegrationItem,
  MyIntegrationsResponse,
} from "@shared/api/generated";
import {
  advanceLogin,
  afterCode,
  CLI_LOGIN_CELLS,
  cellLogin,
  startedLogin,
} from "@/app/[locale]/dev/connectors/cliLoginFixtures";
import {
  ACCOUNT_NAMES,
  AWS_CLI,
  accountsFor,
  draftedConnector,
  draftedGitlab,
  draftedKubectl,
  GITHUB_CLI,
  PENDING_KEY_MARKER,
  REFUSED_KEY_MARKER,
  RESEND,
  STRIPE_SDK,
  TWILIO,
  toolsFor,
} from "@/app/[locale]/dev/connectors/fixtures";
import type { CliLoginState } from "@/features/integrations/types";
import {
  firstKeyMethod,
  isLiveLogin,
} from "@/features/integrations/utils/connectMethods";
import type { FixtureReply, FixtureRequest } from "./fixtureTransport";

const CATALOG: MyIntegrationItem[] = [
  RESEND,
  GITHUB_CLI,
  STRIPE_SDK,
  AWS_CLI,
  TWILIO,
  draftedConnector(null),
  draftedKubectl(null),
  draftedGitlab(null),
  ...CLI_LOGIN_CELLS.map(({ integration }) => integration),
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

/** One field of a JSON request body, undefined when absent. */
function bodyField(body: unknown, field: string): unknown {
  if (typeof body !== "object" || body === null) return undefined;
  return Reflect.get(body, field);
}

function bodyText(body: unknown, field: string): string {
  const value = bodyField(body, field);
  return typeof value === "string" ? value : "";
}

/** Neutral stand-ins: the gallery shows that an error renders, never the server's own wording. */
const FIXTURE_REFUSED = "The fixture server refused these credentials";
const FIXTURE_INCOMPLETE = "The fixture server needs every field filled in";
const FIXTURE_NO_KEY_METHOD = "The fixture connector has no key method";
const FIXTURE_NOT_WAITING = "The fixture sign-in is not waiting for a code";

/** Why the fixture server would not take the entered fields, or null when it would. */
function fieldProblem(
  integration: MyIntegrationItem,
  entered: Record<string, string>,
): string | null {
  const method = integration.connector && firstKeyMethod(integration.connector);
  if (!method) return FIXTURE_NO_KEY_METHOD;
  if (Object.values(entered).some((v) => v.includes(REFUSED_KEY_MARKER))) {
    return FIXTURE_REFUSED;
  }
  const complete = method.fields.every((field) => entered[field.name]?.trim());
  return complete ? null : FIXTURE_INCOMPLETE;
}

function enteredFields(body: unknown): Record<string, string> {
  const fields = bodyField(body, "connector_fields");
  if (typeof fields !== "object" || fields === null) return {};
  return Object.fromEntries(
    Object.entries(fields).filter(
      (entry): entry is [string, string] => typeof entry[1] === "string",
    ),
  );
}

/** The connect endpoint's answer for a key method's fields. */
function connectReply(id: string, body: unknown): FixtureReply {
  const integration = connectorNamed(id);
  const entered = enteredFields(body);
  if (
    Object.values(entered).some((value) => value.includes(PENDING_KEY_MARKER))
  )
    return { kind: "hang" };
  const problem = fieldProblem(integration, entered);
  const reply: ConnectIntegrationResponse = {
    integrationId: id,
    name: integration.name,
    message: null,
    redirectUrl: null,
    toolsCount: null,
    status: problem ? "error" : "connected",
    accountLabel: problem ? null : (ACCOUNT_NAMES[id] ?? null),
    error: problem,
    credentialRefused: problem === FIXTURE_REFUSED,
  };
  return respond(reply);
}

interface GalleryLogin {
  login: CliLoginState;
  polls: number;
  /** A cell's pinned phase stays put until the user acts on it. */
  moving: boolean;
}

const logins = new Map<string, GalleryLogin>();

function loginFor(id: string): GalleryLogin | undefined {
  const known = logins.get(id);
  if (known) return known;
  const pinned = cellLogin(id);
  if (!pinned) return undefined;
  const entry = { login: pinned, polls: 0, moving: false };
  logins.set(id, entry);
  return entry;
}

const LOGIN_ROUTES: Route[] = [
  {
    method: "GET",
    pattern: /^\/api\/v1\/integrations\/([^/]+)\/cli-login$/,
    reply: (id) => {
      const entry = loginFor(id);
      if (!entry) return respond(null);
      if (entry.moving) {
        entry.polls += 1;
        entry.login = advanceLogin(
          entry.login,
          entry.polls,
          ACCOUNT_NAMES[GITHUB_CLI.id],
        );
      }
      return respond(entry.login);
    },
  },
  {
    method: "POST",
    pattern: /^\/api\/v1\/integrations\/([^/]+)\/cli-login$/,
    reply: (id) => {
      const entry = loginFor(id);
      if (entry && isLiveLogin(entry.login)) return respond(entry.login);
      const started = startedLogin(`gallery-${id}-${Date.now()}`);
      logins.set(id, { login: started, polls: 0, moving: true });
      return respond(started);
    },
  },
  {
    method: "POST",
    pattern: /^\/api\/v1\/integrations\/([^/]+)\/cli-login\/code$/,
    reply: (id, body) => {
      const entry = loginFor(id);
      const login = entry?.login;
      if (
        !entry ||
        login?.phase !== "waiting" ||
        login.sessionId !== bodyText(body, "sessionId")
      ) {
        return {
          kind: "reject",
          message: FIXTURE_NOT_WAITING,
        };
      }
      entry.login = afterCode(login, bodyText(body, "code"));
      entry.moving = true;
      return respond(entry.login);
    },
  },
  {
    method: "DELETE",
    pattern: /^\/api\/v1\/integrations\/([^/]+)\/cli-login$/,
    reply: (id) => {
      const entry = loginFor(id);
      if (!entry) return respond(null);
      if (isLiveLogin(entry.login)) {
        const { sessionId, expiresAt } = entry.login;
        entry.login = { phase: "cancelled", sessionId, expiresAt };
        entry.moving = false;
      }
      return respond(entry.login);
    },
  },
];

function decisionReply(_id: string, body: unknown): FixtureReply {
  const decision: ApprovalDecisionRequest["decision"] =
    bodyText(body, "decision") === "approve" ? "approve" : "deny";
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
    reply: (id) => respond(toolsFor(id)),
  },
  ...LOGIN_ROUTES,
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
