import { describe, expect, it } from "vitest";
import { activityMarkdown } from "./activityEntries";

describe("activityMarkdown", () => {
  it("shows a recorded entry by its event's label and its facts, never a code sentence", () => {
    const markdown = activityMarkdown([
      {
        at: "2026-12-15T09:40:00",
        event: "run_skipped",
        facts: { reason: "usage_limit", period: "day" },
      },
    ]);

    expect(markdown).toBe(
      "- **Run skipped** · Dec 15, 9:40 AM · `reason` usage_limit · `period` day",
    );
  });

  it("keeps a line GAIA wrote, and a legacy entry's detail, as written", () => {
    const markdown = activityMarkdown([
      { text: "Looked at the inbox; nothing new.", facts: {} },
      {
        at: "2026-12-15T09:40:00",
        event: "scheduled",
        facts: {},
        text: "run at 2026-12-16T09:00:00, by GAIA",
      },
    ]);

    expect(markdown).toBe(
      "- Looked at the inbox; nothing new.\n" +
        "- **Scheduled** · Dec 15, 9:40 AM · run at 2026-12-16T09:00:00, by GAIA",
    );
  });
});
