import { expect } from "e2e";
import { test } from "./support/fixtures";
import { apiUrl } from "./support/flows/api";
import { SIM_ENABLED, sendMessage } from "./support/harness";

/**
 * A temporary chat promises that nothing of it is kept. A leak would show nowhere on screen,
 * so these look where it would be: the server's chats, and everything the browser stores.
 */

const SECRET = "The walrus sings at midnight.";
/** The replies are scripted by the sim stack. */
const NEEDS_SIM = { skip: !SIM_ENABLED && "needs mise dev --sim" };
const SAVED_CHAT = "gaia_temporary_chat";

/** The names of the browser's stores that hold text, in local, session and IndexedDB storage. */
const STORES_HOLDING = async (text: string): Promise<string[]> => {
  const holding = [localStorage, sessionStorage].flatMap((storage) =>
    Object.keys(storage).filter((key) => storage.getItem(key)?.includes(text)),
  );
  const done = <T>(request: IDBRequest<T>) =>
    new Promise<T>((resolve, reject) => {
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  for (const { name } of await indexedDB.databases()) {
    if (!name) continue;
    const db = await done(indexedDB.open(name));
    for (const store of db.objectStoreNames) {
      const rows = await done(
        db.transaction(store).objectStore(store).getAll(),
      );
      if (JSON.stringify(rows).includes(text)) holding.push(`${name}/${store}`);
    }
    db.close();
  }
  return holding;
};

const openChatId = (key: string) =>
  JSON.parse(sessionStorage.getItem(key) ?? "null")?.id;

test.describe("temporary chat", () => {
  test(
    "leaves nothing on the server or in the browser once it is ended",
    NEEDS_SIM,
    async ({ account, app, browser, request, screen }) => {
      await app.open("/c");
      await screen.getByRole("button", "Temporary chat").tap();
      await screen.getByRole("heading", "Temporary chat").waitFor();
      await sendMessage({ app, browser, screen }, `[[say:${SECRET}]]`);
      await screen.getByText(SECRET).last().waitFor();
      const id = await browser.evaluate(openChatId, SAVED_CHAT);
      const whileOpen = await browser.evaluate(STORES_HOLDING, SECRET);

      await screen.getByRole("button", "End chat").tap();
      await screen.getByRole("button", "Temporary chat").waitFor();

      const chat = () =>
        request.get(apiUrl(`/api/v1/conversations/${id}`), {
          headers: account.headers,
        });
      await expect.poll(async () => (await chat()).status).toBe(404);
      expect(whileOpen).toEqual([]);
      expect(await browser.evaluate(STORES_HOLDING, SECRET)).toEqual([]);
      expect(
        await browser.evaluate(
          (key) => sessionStorage.getItem(key),
          SAVED_CHAT,
        ),
      ).toBeNull();
    },
  );

  test(
    "is still there, and still temporary, after a reload",
    NEEDS_SIM,
    async ({ app, browser, screen }) => {
      await app.open("/c");
      await screen.getByRole("button", "Temporary chat").tap();
      await sendMessage({ app, browser, screen }, `[[say:${SECRET}]]`);
      await screen.getByText(SECRET).last().waitFor();

      await browser.reload();

      await expect(screen.getByText(SECRET).last()).toBeVisible();
      await expect(screen.getByRole("button", "End chat")).toBeVisible();
      await expect(browser).toHaveURL(/\/c$/);
    },
  );
});
