import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";

interface BriefingList {
  briefings: Array<{ briefing_id: string; headline: string }>;
}

test.describe("briefings", { tags: ["briefings"] }, () => {
  test("the newest brief opens, and its full page keeps the headline", async ({
    app,
    request,
    screen,
  }) => {
    const response = await request.get(apiUrl("/api/v1/briefings"));
    expect(response.status).toBe(200);
    const { briefings } = await response.json<BriefingList>();
    const newest = briefings[0];
    expect(newest, "the dev seed seeds briefings").toBeDefined();

    await app.open("/briefings");
    const card = screen.getByRole("button", `Open brief: ${newest.headline}`);
    await expect(card).toBeVisible();

    await card.tap();
    await expect(screen.getByRole("dialog", newest.headline)).toBeVisible();

    // The shareable full page is the artifact a brief is sent as.
    await app.open(`/brief/${newest.briefing_id}`);
    await expect(
      screen.getByText(newest.headline, { exact: false }).first(),
    ).toBeVisible();
  });
});
