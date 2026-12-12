import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import * as path from "node:path";
import { afterAll, describe, expect, it, vi } from "vitest";

const install = mkdtempSync(path.join(tmpdir(), "gaia-up-domain-"));
mkdirSync(path.join(install, "packages", "cli", "selfhost"), {
  recursive: true,
});
writeFileSync(
  path.join(install, "packages", "cli", "selfhost", ".env"),
  "WEB_HOST_PORT=80\nHTTPS_HOST_PORT=443\nGAIA_DOMAIN=gaia.test\nGAIA_LINK_DOMAIN=go.gaia.test\nGAIA_VERSION=v0.7.0\n",
);

/** The order the data upgrade and the stack start ran in. */
const order = vi.hoisted(() => ({ calls: [] as string[] }));
vi.mock("../../src/upgrades/runner.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/upgrades/runner.js")>()),
  runUpgradeSteps: async (install: { repoPath: string }) => {
    order.calls.push(`upgrade ${install.repoPath}`);
    return { applied: [] };
  },
}));

const readiness = vi.hoisted(() => ({
  waitForUpReadiness: vi.fn(async () => ({ ready: true })),
}));

vi.mock("../../src/lib/version.js", () => ({
  CLI_VERSION: "0.0.1-test",
  GAIA_RELEASE_IMAGE_TAG: "v0.7.0",
}));
vi.mock("../../src/lib/config.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/config.js")>()),
  readConfig: () => null,
  updateConfig: () => undefined,
}));
vi.mock("../../src/lib/answers.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/answers.js")>()),
  resolveRecordedInstall: () => install,
}));
vi.mock("../../src/lib/install-root.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/install-root.js")>()),
  isGaiaInstall: () => true,
  isSelfhostOrUnconfigured: async () => true,
  detectSetupMode: async () => "selfhost",
}));
vi.mock("../../src/lib/service-starter.js", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("../../src/lib/service-starter.js")
  >()),
  startServices: async () => {
    order.calls.push("start");
    return { startedServices: 0 };
  },
  installedReleaseImages: async () => ["gaia", "gaia-web"],
}));
vi.mock("../../src/lib/prerequisite-install.js", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("../../src/lib/prerequisite-install.js")
  >()),
  ensurePrerequisites: async () => "ready",
}));
vi.mock("../../src/lib/image-availability.js", () => ({
  findReleaseImageGap: async () => null,
}));
const portChecks = vi.hoisted(() => ({
  runPortChecks: vi.fn(async () => ({ overrides: {}, moved: [] })),
}));
vi.mock("../../src/lib/flow-utils.js", () => portChecks);
vi.mock("../../src/commands/up/preflight.js", async (importOriginal) => ({
  ...(await importOriginal<
    typeof import("../../src/commands/up/preflight.js")
  >()),
  checkHostResources: async () => ({ warnings: [] }),
}));
const envSetup = vi.hoisted(() => ({
  runEnvSetup: vi.fn(async () => undefined),
}));
vi.mock("../../src/lib/env-setup.js", () => envSetup);
const localName = vi.hoisted(() => ({
  setUpLocalName: vi.fn(async () => "gaia"),
}));
vi.mock("../../src/lib/local-name.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../src/lib/local-name.js")>()),
  ...localName,
}));
vi.mock("../../src/lib/readiness.js", () => readiness);
vi.mock("../../src/lib/setup-endpoints.js", () => ({
  readSetupEndpoint: async () => ({ data: { needs_setup: false } }),
}));

import { runUpFlow } from "../../src/commands/up/flow.js";
import type { UpOutcome } from "../../src/commands/up/summary.types.js";
import { createStore } from "../../src/ui/store.js";

afterAll(() => rmSync(install, { recursive: true, force: true }));

describe("gaia up again on an install with a domain, without --domain", () => {
  it("waits for GAIA where the install serves it, and sends the browser to the domain", async () => {
    const store = createStore();

    await runUpFlow(store, { yes: true });

    expect(store.currentState.error).toBeNull();
    expect(readiness.waitForUpReadiness).toHaveBeenCalledWith(
      store,
      { apiUrl: "http://localhost/api/v1", webPort: 80 },
      expect.any(Function),
    );
    const outcome = store.currentState.data.upOutcome as UpOutcome;
    expect(outcome.webUrl).toBe("https://gaia.test");
    expect(outcome.localCertificate).toBe(true);
    // Caddy redirects a LAN address to HTTPS for a host it has no certificate for.
    expect(outcome.lanUrls).toEqual([]);
    // The recorded short-link domain is kept; the undecided one is never asked in a --yes run.
    expect(envSetup.runEnvSetup).toHaveBeenLastCalledWith(
      store,
      install,
      "selfhost",
      {},
      expect.objectContaining({ shareDomains: { link: "go.gaia.test" } }),
    );
  });

  it("upgrades the install's data before starting its services", async () => {
    order.calls = [];

    await runUpFlow(createStore(), { yes: true });

    expect(order.calls).toEqual([`upgrade ${install}`, "start"]);
  });

  it("refuses --usercontent-domain naming GAIA's own domain before anything downloads", async () => {
    const store = createStore();

    await runUpFlow(store, { yes: true, usercontentDomain: "gaia.test" });

    expect(store.currentState.error?.message).toMatch(/GAIA itself/);
    expect(portChecks.runPortChecks).not.toHaveBeenCalled();
  });
});

describe("gaia up --no-domain on an install with a domain", () => {
  it("plans the default ports, drops the domain from the settings, and names GAIA on the network", async () => {
    const store = createStore();

    await runUpFlow(store, { yes: true, domain: false });

    expect(store.currentState.error).toBeNull();
    expect(portChecks.runPortChecks).toHaveBeenLastCalledWith(
      store,
      "selfhost",
      expect.objectContaining({
        planned: expect.objectContaining({ 3000: 3000, 3443: 3443 }),
        fixed: {},
      }),
    );
    expect(envSetup.runEnvSetup).toHaveBeenLastCalledWith(
      store,
      install,
      "selfhost",
      {},
      expect.objectContaining({ domain: false, shareDomains: {} }),
    );
    expect(localName.setUpLocalName).toHaveBeenCalled();
    const outcome = store.currentState.data.upOutcome as UpOutcome;
    expect(outcome.webUrl).not.toMatch(/^https:/);
  });
});
