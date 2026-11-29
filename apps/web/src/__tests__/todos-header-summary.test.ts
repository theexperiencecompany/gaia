import { describe, expect, it } from "vitest";
import { todosHeaderSummary } from "@/components/layout/headers/todosHeaderSummary";

const completedThenOpen = [
  { completed: true },
  { completed: true },
  { completed: false },
];

describe("todosHeaderSummary", () => {
  it("counts every row on the completed route for the React list", () => {
    expect(
      todosHeaderSummary({
        pathname: "/todos/completed",
        projectId: null,
        priority: null,
        projects: [],
        todos: completedThenOpen,
        effectSummary: null,
        effectRoute: false,
      }),
    ).toEqual({ pageTitle: "Completed", taskCount: 3 });
  });

  it("counts open rows everywhere else for the React list", () => {
    expect(
      todosHeaderSummary({
        pathname: "/todos",
        projectId: null,
        priority: null,
        projects: [],
        todos: completedThenOpen,
        effectSummary: null,
        effectRoute: false,
      }),
    ).toEqual({ pageTitle: "Inbox", taskCount: 1 });
  });

  it("prefers the Effect list's count and project name on an effect route", () => {
    expect(
      todosHeaderSummary({
        pathname: "/todos/project/project-1",
        projectId: null,
        priority: null,
        projects: [],
        todos: [],
        effectSummary: { token: 1, count: 4, projectName: "Launch" },
        effectRoute: true,
      }),
    ).toEqual({ pageTitle: "Launch", taskCount: 4 });
  });

  it("ignores the Effect summary outside an effect route", () => {
    expect(
      todosHeaderSummary({
        pathname: "/todos/project/project-1",
        projectId: "project-1",
        priority: null,
        projects: [{ id: "project-1", name: "Store project" }],
        todos: completedThenOpen,
        effectSummary: { token: 1, count: 9, projectName: "Stale" },
        effectRoute: false,
      }),
    ).toEqual({ pageTitle: "Store project", taskCount: 1 });
  });

  it("keeps the priority and label titles", () => {
    const base = {
      projectId: null,
      projects: [],
      todos: [],
      effectSummary: null,
      effectRoute: true,
    };

    expect(
      todosHeaderSummary({
        ...base,
        pathname: "/todos/priority/high",
        priority: "high",
      }).pageTitle,
    ).toBe("High Priority");
    expect(
      todosHeaderSummary({
        ...base,
        pathname: "/todos/label/work",
        priority: null,
      }).pageTitle,
    ).toBe("Work");
  });
});
