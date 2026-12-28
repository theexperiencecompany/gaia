// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const post = vi.fn();
vi.mock("@/lib/api/typed", () => ({ api: { post } }));

const { integrationsApi } = await import(
  "@/features/integrations/api/integrationsApi"
);

const LINK = "https://heygaia.io/connect/abc";
const openExternal = vi.fn();
const started = { status: "redirect", name: "Gmail", redirectUrl: LINK };

describe("an app's sign-in started in the desktop app", () => {
  beforeEach(() => {
    post.mockReset().mockResolvedValue(started);
    openExternal.mockReset();
    vi.stubGlobal("api", { isElectron: true, openExternal });
  });
  afterEach(() => vi.unstubAllGlobals());

  it.each([
    ["connect", () => integrationsApi.connectIntegration("gmail")],
    ["marketplace add", () => integrationsApi.addIntegration("gmail")],
  ])(
    "%s opens GAIA's connect link in the browser and stays put",
    async (_name, start) => {
      const before = window.location.href;

      const { status } = await start();

      expect(status).toBe("opened");
      expect(openExternal).toHaveBeenCalledExactlyOnceWith(LINK);
      expect(window.location.href).toBe(before);
      expect(post.mock.calls[0][1].body.return_to).toBe("desktop");
    },
  );

  it("refuses an address that is not a web page", async () => {
    post.mockResolvedValue({ ...started, redirectUrl: "javascript:alert(1)" });

    await expect(integrationsApi.connectIntegration("gmail")).rejects.toThrow(
      "Invalid redirect URL",
    );
    expect(openExternal).not.toHaveBeenCalled();
  });

  it("asks for the provider's own page outside the desktop app", async () => {
    vi.unstubAllGlobals();
    post.mockResolvedValue({ status: "connected", name: "Gmail" });

    await integrationsApi.connectIntegration("gmail");

    expect(post.mock.calls[0][1].body.return_to).toBe("web");
  });

  it("strips deep-link connect and callback query params from redirect_path", async () => {
    vi.unstubAllGlobals();
    window.history.replaceState(
      null,
      "",
      "/integrations?connect=posthog&account=acc_1&tab=analytics",
    );
    post.mockResolvedValue({ status: "connected", name: "PostHog" });

    await integrationsApi.connectIntegration("posthog");

    expect(post.mock.calls[0][1].body.redirect_path).toBe(
      "/integrations?tab=analytics",
    );
  });
});
