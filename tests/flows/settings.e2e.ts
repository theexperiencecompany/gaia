import { expect } from "e2e";
import { test } from "../support/fixtures";
import { apiUrl } from "../support/flows/api";

const PROFESSION = { value: "finance", label: "Finance" };

interface MePreferences {
  onboarding?: { preferences?: { profession?: string | null } };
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
});
