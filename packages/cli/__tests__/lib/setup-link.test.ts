import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import type { SetupStatusResponse } from "@gaia/shared/api/generated";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { pendingSetupToken, setupPageUrl } from "../../src/lib/setup-link.js";

const status = (setup_token_required: boolean) =>
  ({ setup_token_required }) as SetupStatusResponse;

describe("pendingSetupToken", () => {
  let install: string;
  beforeEach(() => {
    install = mkdtempSync(path.join(tmpdir(), "gaia-setup-link-"));
    mkdirSync(path.join(install, "apps", "api"), { recursive: true });
    writeFileSync(
      path.join(install, "apps", "api", ".env"),
      "SETUP_TOKEN=ab12\n",
    );
  });
  afterEach(() => rmSync(install, { recursive: true, force: true }));

  it("reads the token while the server has no owner, or can't say yet", () => {
    expect(pendingSetupToken(install, status(true))).toBe("ab12");
    expect(pendingSetupToken(install, null)).toBe("ab12");
  });

  it("gives nothing once the server has an owner", () => {
    expect(pendingSetupToken(install, status(false))).toBeUndefined();
  });
});

describe("setupPageUrl", () => {
  it("keeps the token in the fragment, which is never sent to a server", () => {
    const url = new URL(setupPageUrl("https://gaia.example.com", "a+b"));

    expect(url.pathname + url.search).toBe("/setup");
    expect(new URLSearchParams(url.hash.slice(1)).get("setup_token")).toBe(
      "a+b",
    );
  });

  it("is the plain page without a token", () => {
    expect(setupPageUrl("http://localhost")).toBe("http://localhost/setup");
  });
});
