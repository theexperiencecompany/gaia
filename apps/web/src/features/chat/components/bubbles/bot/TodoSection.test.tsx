// @vitest-environment jsdom

import type {
  ProjectResponse,
  TodoCardData,
  TodoResponse,
} from "@shared/api/generated";
import { TodoCard } from "@shared/cards/TodoCard";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => null,
}));
const { updateTodo } = vi.hoisted(() => ({ updateTodo: vi.fn() }));
vi.mock("@/features/todo/api/todoApi", () => ({
  todoApi: { updateTodo, getTodoCounts: async () => ({}) },
}));
vi.mock("@/features/integrations/hooks/useIntegrationLookup", () => ({
  useIntegrationLookup: () => ({ getIntegrationIconUrl: () => undefined }),
}));

const EMPTY_CARD: TodoCardData = {
  action: "list",
  message: "",
  todos: null,
  projects: null,
  project_completion: null,
  stats: null,
  counts: null,
  summary: null,
};

const PROJECT: ProjectResponse = {
  id: "proj-1",
  user_id: "u1",
  name: "Work",
  description: null,
  color: null,
  is_default: false,
  todo_count: 4,
  created_at: "2026-11-01T00:00:00Z",
  updated_at: "2026-11-01T00:00:00Z",
};

const TODO = {
  id: "todo-1",
  title: "Pay the rent",
  completed: false,
  priority: "none",
  labels: [],
  subtasks: [],
  workflow_categories: [],
} as unknown as TodoResponse;

describe("a todo ticked in a chat card", () => {
  const tick = () => {
    render(<TodoCard card={{ ...EMPTY_CARD, todos: [TODO] }} />);
    const box = screen.getByRole<HTMLInputElement>("checkbox");
    fireEvent.click(box);
    return box;
  };

  it("is saved and shown done though the todos page never loaded it", async () => {
    updateTodo.mockResolvedValue({ ...TODO, completed: true });
    const box = tick();
    await waitFor(() =>
      expect(updateTodo).toHaveBeenCalledWith("todo-1", { completed: true }),
    );
    expect(box.checked).toBe(true);
  });

  it("is unticked again when the server refuses it", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    updateTodo.mockRejectedValue(new Error("offline"));
    const box = tick();
    await waitFor(() => expect(box.checked).toBe(false));
  });
});

describe("TodoSection", () => {
  it("shows the server's today and upcoming counts beside the stats", () => {
    render(
      <TodoCard
        card={{
          ...EMPTY_CARD,
          action: "stats",
          stats: { total: 10, completed: 5, pending: 5, overdue: 0 },
          counts: { inbox: 1, today: 2, upcoming: 3, completed: 5, overdue: 0 },
        }}
      />,
    );

    expect(screen.getByText("Today").previousSibling?.textContent).toBe("2");
    expect(screen.getByText("Soon").previousSibling?.textContent).toBe("3");
  });

  it("leaves the tiles out when a stored card carries no counts", () => {
    render(
      <TodoCard
        card={{
          ...EMPTY_CARD,
          action: "stats",
          stats: { total: 1, completed: 0, pending: 1, overdue: 0 },
        }}
      />,
    );

    expect(screen.queryByText("Today")).toBeNull();
    expect(screen.queryByText("Soon")).toBeNull();
  });

  it("shows each project's completion the server computed", () => {
    render(
      <TodoCard
        card={{
          ...EMPTY_CARD,
          projects: [PROJECT],
          project_completion: { "proj-1": 75 },
        }}
      />,
    );

    expect(screen.getByText("75%")).toBeDefined();
  });
});
