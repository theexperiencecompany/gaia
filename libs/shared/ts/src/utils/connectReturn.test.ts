import { describe, expect, it } from "vitest";

import {
  readConnectHandback,
  readConnectReturn,
  readIntegrationsPath,
} from "./connectReturn";

const APP = "gaiamobile://integrations/connected";

describe("readConnectReturn", () => {
  it.each([
    [
      `${APP}?oauth_success=true&integration=gmail&account_outcome=added`,
      "connected",
    ],
    [`${APP}?id=github&status=connected&name=GitHub`, "connected"],
    [`${APP}?oauth_error=cancelled`, "dismissed"],
    [`${APP}?oauth_error=account_limit`, "error"],
    [`${APP}?id=github&status=failed&error=expired_state`, "error"],
    [APP, "error"],
  ])("reads %s as %s", (url, outcome) => {
    expect(readConnectReturn(url)).toBe(outcome);
  });
});

describe("readConnectHandback", () => {
  it.each([
    [`${APP}?handback=abc-1_2`, "abc-1_2"],
    [`${APP}?oauth_success=true`, null],
    [APP, null],
  ])("reads %s", (url, code) => {
    expect(readConnectHandback(url)).toBe(code);
  });
});

describe("readIntegrationsPath", () => {
  it.each([
    ["/integrations?connect=gmail", { connect: "gmail", id: null }],
    ["/integrations", { connect: null, id: null }],
    ["/integrations?id=gmail", { connect: null, id: "gmail" }],
    ["/integrations/gmail?connect=gmail", null],
    ["/todos", null],
  ])("reads %s", (path, target) => {
    expect(readIntegrationsPath(path)).toEqual(target);
  });
});
