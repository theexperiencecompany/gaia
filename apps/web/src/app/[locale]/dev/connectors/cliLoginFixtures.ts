import type { CliLoginWaiting, MyIntegrationItem } from "@shared/api/generated";
import type { CliLoginState } from "@/features/integrations/types";

import { GITHUB_CLI } from "./fixtures";

/** A code typed back with this in it is refused, so the card shows the CLI's reason. */
export const REFUSED_CODE_MARKER = "wrong";

const EXPIRES_AT = "2026-11-29T10:10:00Z";
const DEVICE_URL = "https://github.com/login/device";

function session(sessionId: string) {
  return { sessionId, expiresAt: EXPIRES_AT };
}

function waiting(
  sessionId: string,
  shown: Pick<CliLoginWaiting, "userCode" | "needsCode" | "codeError">,
): CliLoginWaiting {
  return {
    phase: "waiting",
    ...session(sessionId),
    verificationUrl: DEVICE_URL,
    ...shown,
  };
}

/** One phase of a CLI sign-in, on a GitHub CLI fixture of its own so its poll keeps answering that phase. */
export interface CliLoginCell {
  state: string;
  integration: MyIntegrationItem;
  login: CliLoginState;
}

function cell(slug: string, state: string, login: CliLoginState): CliLoginCell {
  return {
    state,
    integration: { ...GITHUB_CLI, id: `${GITHUB_CLI.id}--${slug}` },
    login,
  };
}

export const CLI_LOGIN_CELLS: CliLoginCell[] = [
  cell("starting", "sign-in starting", {
    phase: "starting",
    ...session("gallery-starting"),
  }),
  cell(
    "code",
    "waiting, code to enter",
    waiting("gallery-code", {
      userCode: "8F2C-41DA",
      needsCode: false,
      codeError: null,
    }),
  ),
  cell(
    "code-back",
    "waiting, code to bring back",
    waiting("gallery-code-back", {
      userCode: null,
      needsCode: true,
      codeError: null,
    }),
  ),
  cell(
    "code-refused",
    "code brought back, refused",
    waiting("gallery-code-refused", {
      userCode: null,
      needsCode: true,
      codeError:
        "GitHub CLI didn't take that code. Copy it again from the page.",
    }),
  ),
  cell("completing", "checking the sign-in", {
    phase: "completing",
    ...session("gallery-completing"),
  }),
  cell("connected", "signed in", {
    phase: "connected",
    ...session("gallery-connected"),
    accountLabel: "acme-bot",
  }),
  cell("failed", "sign-in failed", {
    phase: "failed",
    ...session("gallery-failed"),
    error: "GitHub CLI didn't accept the sign-in. Sign in again.",
    failure: "refused",
  }),
  cell("timed-out", "sign-in timed out", {
    phase: "timed_out",
    ...session("gallery-timed-out"),
  }),
];

/** The phase a fixture GitHub CLI cell's sign-in stays in, for the transport to answer its polls with. */
export function cellLogin(integrationId: string): CliLoginState | undefined {
  return CLI_LOGIN_CELLS.find(
    ({ integration }) => integration.id === integrationId,
  )?.login;
}

export function startedLogin(sessionId: string): CliLoginState {
  return { phase: "starting", ...session(sessionId) };
}

/** Polls a live gallery sign-in waits before it counts as approved in the browser. */
const POLLS_UNTIL_APPROVED = 4;

/**
 * Where an interactive sign-in is on its next poll, moved on as the server's driver
 * would: the link and code show, the user approves a few polls later, the login is kept.
 */
export function advanceLogin(
  login: CliLoginState,
  polls: number,
  accountLabel: string,
): CliLoginState {
  switch (login.phase) {
    case "starting":
      return waiting(login.sessionId, {
        userCode: "5D8E-20A7",
        needsCode: false,
        codeError: null,
      });
    case "waiting":
      return polls >= POLLS_UNTIL_APPROVED && !login.needsCode
        ? { phase: "completing", ...session(login.sessionId) }
        : login;
    case "completing":
      return {
        phase: "connected",
        ...session(login.sessionId),
        accountLabel,
      };
    default:
      return login;
  }
}

/** The CLI took the code typed back, or refused one with the marker in it. */
export function afterCode(login: CliLoginWaiting, code: string): CliLoginState {
  return code.includes(REFUSED_CODE_MARKER)
    ? { ...login, codeError: "That code didn't work. Copy it again." }
    : { phase: "completing", ...session(login.sessionId) };
}
