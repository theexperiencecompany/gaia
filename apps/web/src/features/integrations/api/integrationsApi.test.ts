// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";

const { post } = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock("@/lib/api/typed", () => ({ api: { post } }));

import { integrationsApi } from "./integrationsApi";

afterEach(() => window.history.replaceState(null, "", "/"));

it("comes back from a sign-in to the page, not to the link that asked for it", async () => {
  // The router takes ?connect off a moment later; coming back to it starts the sign-in again.
  window.history.replaceState(
    null,
    "",
    "/integrations?connect=notion&account=a1&view=list&oauth_error=cancelled",
  );
  post.mockResolvedValue({ status: "connected", name: "Notion" });

  await integrationsApi.connectIntegration("notion");

  expect(post.mock.calls[0][1].body.redirect_path).toBe(
    "/integrations?view=list",
  );
});
