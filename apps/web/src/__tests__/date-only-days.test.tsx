// @vitest-environment jsdom
/** A day with no time stays that day for a reader west of UTC. */
import { bucketDate } from "@shared/tool-utils";
import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { BlogCard } from "@/features/blog/components/BlogCard";

const originalTz = process.env.TZ;
afterEach(() => {
  process.env.TZ = originalTz;
});

describe("a day with no time", () => {
  it("dates a blog card as its article does", () => {
    process.env.TZ = "America/New_York";
    render(
      <BlogCard
        titleAs="h2"
        blog={{
          slug: "s",
          title: "T",
          description: "",
          date: "2025-12-04",
          category: "News",
          authors: [],
          image: "",
        }}
      />,
    );
    expect(screen.getByText("Dec 4, 2025")).toBeTruthy();
  });

  it.each([
    ["2026-09-18T20:00:00-04:00", "2026-09-18"],
    ["2026-09-19T01:00:00+05:30", "2026-09-19"],
    ["2026-09-18T20:00:00Z", "2026-09-18"],
    ["2026-09-18", "2026-09-18"],
  ])("files %s under its own day", (input, day) => {
    expect(bucketDate(input)).toBe(day);
  });
});
