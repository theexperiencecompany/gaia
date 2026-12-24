import { describe, expect, it } from "vitest";
import { filledSections } from "@/features/tasks/model/filledSections";

describe("filledSections", () => {
  it("shows a person's own note without GAIA's empty headings", () => {
    const canvas = [
      "Room B14-Ost, 40 slides at most",
      "## Standing rules",
      "<!-- one line each -->",
      "## Done when",
      "- The slides are sent",
      "## Learnings",
    ].join("\n\n");

    expect(filledSections(canvas)).toBe(
      "Room B14-Ost, 40 slides at most\n\n## Done when\n\n- The slides are sent",
    );
  });

  it("keeps a heading whose words are all under smaller headings", () => {
    const canvas = "## Key Details\n\n### Priya\n\npriya@gaia.example";

    expect(filledSections(canvas)).toBe(canvas);
  });

  it("is empty for notes nothing is written in yet", () => {
    expect(filledSections("# Thesis\n\n## Context\n\n<!-- why -->\n")).toBe("");
  });
});
