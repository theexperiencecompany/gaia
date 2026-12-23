// @vitest-environment jsdom
/** A day with no time stays that day for a reader west of UTC. */
import { bucketDate } from "@shared/tool-utils";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BlogCard } from "@/features/blog/components/BlogCard";
import DateFieldChip from "@/features/todo/components/fields/DateFieldChip";

const originalTz = process.env.TZ;
afterEach(() => {
  process.env.TZ = originalTz;
});

describe("a day with no time", () => {
  it.each([
    ["America/New_York", "2030-01-15T05:00:00.000Z"],
    ["Asia/Kolkata", "2030-01-14T18:30:00.000Z"],
  ])(
    "is the due date picked in %s, saved and shown again",
    async (zone, saved) => {
      process.env.TZ = zone;
      const onChange = vi.fn();
      const input = () =>
        screen.findByLabelText<HTMLInputElement>("Select due date");
      const { rerender } = render(
        <DateFieldChip onChange={onChange} timezone={zone} />,
      );
      fireEvent.click(screen.getByRole("button", { name: /due date/i }));

      fireEvent.change(await input(), { target: { value: "2030-01-15" } });
      expect(onChange).toHaveBeenCalledWith(saved, zone);

      rerender(
        <DateFieldChip value={saved} onChange={onChange} timezone={zone} />,
      );
      fireEvent.click(screen.getByRole("button", { name: /due date/i }));
      expect((await input()).value).toBe("2030-01-15");
    },
  );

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
