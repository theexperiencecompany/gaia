// @vitest-environment jsdom
/** /todos reads its filters from the URL in the browser, so the page itself prerenders. */
import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

let search = "";
const TodoListPage = vi.fn((_props: { filters: unknown }) => null);

vi.mock("next/navigation", () => ({
  useSearchParams: () => new URLSearchParams(search),
}));
vi.mock("@/features/todo/components/TodoListPage", () => ({
  default: TodoListPage,
}));

const { default: TodosPage } = await import("@/app/[locale]/(main)/todos/page");

describe("TodosPage", () => {
  it.each([
    ["", { completed: false }],
    ["project=p1&completed=true", { project_id: "p1", completed: true }],
    ["priority=high", { priority: "high", completed: false }],
    ["priority=urgent", { completed: false }],
  ])("reads the filters of ?%s", (query, filters) => {
    search = query;
    render(<TodosPage />);
    expect(TodoListPage.mock.lastCall?.[0]).toEqual({ filters });
  });
});
