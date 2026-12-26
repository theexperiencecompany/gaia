import { expect } from "e2e";
import { test } from "../support/fixtures";
import { apiUrl } from "../support/flows/api";

const PROFESSION = { value: "finance", label: "Finance" };

interface MePreferences {
  onboarding?: { preferences?: { profession?: string | null } };
}

/** Runs in the page: each switch that covers words or sticks out of its card. */
function switchesInTheWay(): string[] {
  const problems: string[] = [];
  for (const list of document.querySelectorAll('[role="tablist"]')) {
    const card = list.closest("section");
    if (!card) continue;
    const at = list.getBoundingClientRect();
    if (at.right > card.getBoundingClientRect().right)
      problems.push(`${list.textContent} sticks out of its card`);
    const words = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
    while (words.nextNode()) {
      const { currentNode: word } = words;
      if (list.contains(word) || !word.textContent?.trim()) continue;
      const range = document.createRange();
      range.selectNodeContents(word);
      for (const box of range.getClientRects()) {
        const isUnder =
          box.left < at.right &&
          box.right > at.left &&
          box.top < at.bottom &&
          box.bottom > at.top;
        if (isUnder)
          problems.push(`${list.textContent} covers ${word.textContent}`);
      }
    }
  }
  return problems;
}

test.describe("settings", () => {
  test("keeps a changed profession after a reload", async ({
    account,
    agent,
    app,
    browser,
    request,
    screen,
  }) => {
    await app.open("/settings/preferences");
    await screen.getByText("Profession", { exact: true }).waitFor();

    // The page saves a second after the last change; reloading sooner drops it.
    const saved = browser.waitForResponse({
      method: "PATCH",
      url: /\/api\/v1\/onboarding\/preferences$/,
    });
    // A recorded reload replays faster than the autosave, so the test does its own.
    await agent.act(
      "Change the profession to {profession}. Do not reload the page.",
      { params: { profession: PROFESSION.label } },
    );
    // The profession select's trigger is a button named for its current value.
    await screen.getByRole("button", PROFESSION.label).waitFor();
    expect((await saved).status).toBeLessThan(400);

    await browser.reload();

    await expect(screen.getByRole("button", PROFESSION.label)).toBeVisible();
    const me = await request.get(apiUrl("/api/v1/user/me"), {
      headers: account.headers,
    });
    expect(
      (await me.json<MePreferences>()).onboarding?.preferences?.profession,
    ).toBe(PROFESSION.value);
  });

  // The Month/Today switch lay over the words beside it, and Day by day's ran out of its card.
  test("shows Usage on a phone with no switch over the words", async ({
    account: _signedIn,
    app,
    browser,
    screen,
  }) => {
    await browser.setViewport({ width: 390, height: 844 });
    await app.open("/settings/usage");
    await screen.getByText("Day by day", { exact: true }).waitFor();

    expect(await browser.evaluate(switchesInTheWay)).toEqual([]);
  });
});
