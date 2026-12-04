import { test } from "@e2e-dev/web";
import { type APIRequest, expect } from "e2e";
import { apiUrl } from "../support/flows/api";

interface MemoryPage {
  memories: Array<{ id: string; content: string }>;
}

const PREFIX = "E2E memory";

/** Delete only memories this suite created, so a failed run cannot leak or touch real ones. */
async function forgetLeaks(request: APIRequest) {
  const response = await request.get(apiUrl("/api/v1/memory?page_size=100"));
  if (response.status !== 200) return;
  const { memories } = await response.json<MemoryPage>();
  for (const memory of memories) {
    if (memory.content.startsWith(PREFIX)) {
      await request.delete(apiUrl(`/api/v1/memory/${memory.id}`));
    }
  }
}

test.describe("memory", () => {
  test("adds a memory, keeps it after a reload, and forgets it", async ({
    app,
    browser,
    request,
    screen,
  }) => {
    const content = `${PREFIX} ${Date.now()}: my favorite tea is genmaicha.`;
    await forgetLeaks(request);

    try {
      await app.open("/settings/memory");
      await screen.getByRole("tab", "All").tap();

      await screen.getByRole("button", "Add memory").tap();
      await screen.getByPlaceholder(/allergic to peanuts/).fill(content);
      const saved = browser.waitForResponse({
        method: "POST",
        url: /\/api\/v1\/memory$/,
      });
      await screen.getByRole("button", "Save memory").tap();
      expect((await saved).status).toBeLessThan(400);

      await expect(
        screen.getByText(content, { exact: false }).first(),
      ).toBeVisible();

      await browser.reload();
      await screen.getByRole("tab", "All").tap();
      await expect(
        screen.getByText(content, { exact: false }).first(),
      ).toBeVisible();

      await screen.getByRole("button", "Forget memory").tap();
      await screen
        .getByRole("dialog")
        .getByRole("button", { name: "Forget", exact: false })
        .tap();

      await expect(screen.getByText(content, { exact: false })).toHaveCount(0);
    } finally {
      await forgetLeaks(request);
    }
  });
});
