import { test } from "@e2e-dev/web";
import { expect } from "e2e";

const INSTRUCTIONS = "Custom instructions";
const SAVE_ROUTE = /\/api\/v1\/instructions\//;

test.describe("custom instructions", () => {
  test("saves an instruction and keeps it after a reload", async ({
    app,
    browser,
    screen,
  }) => {
    await app.open("/settings/instructions");
    const field = screen.getByLabel(INSTRUCTIONS);
    await expect(field).toBeVisible();

    const original = await field.inputValue();
    const instruction = `Always answer in British English. ${Date.now()}`;

    const save = async (value: string) => {
      await screen.getByLabel(INSTRUCTIONS).fill(value);
      const saved = browser.waitForResponse({
        method: "PUT",
        url: SAVE_ROUTE,
      });
      await screen.getByRole("button", "Save").tap();
      expect((await saved).status).toBeLessThan(400);
    };

    try {
      await save(instruction);
      await browser.reload();

      await expect(screen.getByLabel(INSTRUCTIONS)).toHaveValue(instruction);
    } finally {
      // The instruction is global, so leave the account as it was even on failure.
      await app.open("/settings/instructions");
      const restore = screen.getByLabel(INSTRUCTIONS);
      if ((await restore.inputValue()) !== original) {
        await save(original);
      }
    }
  });
});
