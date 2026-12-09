import { type APIRequest, expect } from "e2e";
import { type Account, test } from "../support/fixtures";
import { apiUrl } from "../support/flows/api";

interface MemoryPage {
  memories: Array<{ id: string }>;
}

interface CreatedMemory {
  success: boolean;
  message: string;
}

async function remember(
  request: APIRequest,
  account: Account,
  content: string,
): Promise<void> {
  const response = await request.post(apiUrl("/api/v1/memory"), {
    json: { content },
    headers: account.headers,
  });
  const body = await response.json<CreatedMemory>();
  if (!body.success) {
    throw new Error(`memory create failed: ${body.message}`);
  }
}

/** The dev-user delete leaves memories behind, so the account's own are removed here. */
const memoryTest = test.extend<{ forgetAll: undefined }>({
  forgetAll: [
    async ({ account, request }, use) => {
      try {
        await use(undefined);
      } finally {
        const listed = await request.get(
          apiUrl("/api/v1/memory?page_size=100"),
          { headers: account.headers },
        );
        expect(listed.status).toBe(200);
        const { memories } = await listed.json<MemoryPage>();
        for (const memory of memories) {
          await request.delete(apiUrl(`/api/v1/memory/${memory.id}`), {
            headers: account.headers,
          });
        }
      }
    },
    { auto: true },
  ],
});

test.describe("memory", () => {
  memoryTest(
    "adds a memory and keeps it after a reload",
    async ({ agent, app, browser, screen }) => {
      const content = "My favorite tea is genmaicha.";
      await app.open("/settings/memory");
      // Adding lives on the All tab; the page opens on Folders.
      await screen.getByRole("tab", "All").tap();
      await screen.getByRole("button", "Add memory").waitFor();

      await agent.act("Add a memory that says {content}.", {
        params: { content },
      });
      await screen.getByText(content, { exact: false }).first().waitFor();

      await browser.reload();
      await screen.getByRole("tab", "All").tap();

      await expect(
        screen.getByText(content, { exact: false }).first(),
      ).toBeVisible();
    },
  );

  memoryTest(
    "forgets one memory and keeps the other",
    async ({ account, agent, app, request, screen }) => {
      const kept = "I live in Lisbon.";
      const forgotten = "I am allergic to cats.";
      await remember(request, account, kept);
      await remember(request, account, forgotten);
      await app.open("/settings/memory");
      await screen.getByRole("tab", "All").tap();
      await screen.getByText(forgotten, { exact: false }).first().waitFor();

      await agent.act("Forget the memory that says {content}.", {
        params: { content: forgotten },
      });

      await expect(screen.getByText(forgotten, { exact: false })).toHaveCount(
        0,
      );
      await expect(
        screen.getByText(kept, { exact: false }).first(),
      ).toBeVisible();
    },
  );
});
