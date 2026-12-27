import type { TaskCardAction, TimelineCard } from "@shared/api/generated";
import { describe, expect, it } from "vitest";
import { plain } from "@/features/tasks/dev/flows/make";
import { eachTaskOnce } from "@/features/tasks/model/chatCards";

const card = (action: TaskCardAction, ...ids: string[]): TimelineCard => ({
  key: `${action} ${ids.join()}`,
  card: {
    tool_name: "task_data",
    timestamp: "2026-12-27T10:00:00Z",
    data: { action, tasks: ids.map((id) => plain(id, { id })) },
  },
});

const shown = (...cards: TimelineCard[]) =>
  eachTaskOnce(cards).map(({ card }) =>
    card.tool_name === "task_data"
      ? [card.data.action, ...card.data.tasks.map(({ id }) => id)]
      : [card.tool_name],
  );

describe("eachTaskOnce", () => {
  it("leaves out a list that was only looked up to change some of it", () => {
    expect(
      shown(
        card("listed", "plumber", "insurance", "rent"),
        card("finished", "plumber"),
        card("updated", "insurance"),
      ),
    ).toEqual([
      ["finished", "plumber"],
      ["updated", "insurance"],
    ]);
  });

  it("shows a list nothing of which changed", () => {
    expect(shown(card("listed", "rent"), card("created", "milk"))).toEqual([
      ["listed", "rent"],
      ["created", "milk"],
    ]);
  });

  it("shows a task changed twice as it stands last", () => {
    expect(
      shown(card("created", "milk", "bread"), card("updated", "milk")),
    ).toEqual([
      ["created", "bread"],
      ["updated", "milk"],
    ]);
  });
});
