import { expect } from "e2e";
import { test } from "../support/fixtures";

const INSTRUCTIONS = "Custom instructions";
const INSTRUCTION = "Always answer in British English.";

test.describe("custom instructions", () => {
  test("saves an instruction and keeps it after a reload", async ({
    agent,
    app,
    browser,
    screen,
  }) => {
    await app.open("/settings/instructions");
    await screen.getByLabel(INSTRUCTIONS).waitFor();

    const saved = browser.waitForResponse({
      method: "PUT",
      url: /\/api\/v1\/instructions\//,
    });
    await agent.act(
      "Set the custom instructions to {instruction} and save them.",
      {
        params: { instruction: INSTRUCTION },
      },
    );
    expect((await saved).status).toBeLessThan(400);

    await browser.reload();

    await expect(screen.getByLabel(INSTRUCTIONS)).toHaveValue(INSTRUCTION);
  });
});
