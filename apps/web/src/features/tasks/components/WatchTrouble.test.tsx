// @vitest-environment jsdom
import type { TaskWatch } from "@shared/api/generated";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import WatchTrouble from "@/features/tasks/components/WatchTrouble";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { cadenceChoices } from "@/features/tasks/model/watchModel";

vi.mock("@/features/integrations/hooks/useIntegrations", () => ({
  useIntegrations: () => ({ connectIntegration: vi.fn() }),
}));
vi.mock("@/features/tasks/hooks/useAppName", () => ({
  useAppName: () => (id: string) => id,
}));

afterEach(cleanup);

const blind = (why?: string) =>
  ({
    need: "blind",
    state: "waiting",
    when: {
      watch: {
        kind: "state",
        source: { rung: "page", site: "Camera House" },
        blind: { reason: "blocked", why },
      },
    },
  }) as unknown as Task;

function show(task: Task) {
  const onRetry = vi.fn();
  render(
    <WatchTrouble
      task={task}
      onRetry={onRetry}
      onChangeWatch={vi.fn()}
      onStop={vi.fn()}
      onAsk={vi.fn()}
    />,
  );
  return onRetry;
}

it("says why GAIA can't see it, that it goes on trying, and how to put it right", () => {
  const onRetry = show(blind("the shop turns GAIA away as a robot"));
  expect(screen.getByText("Blocked by Camera House")).toBeTruthy();
  expect(
    screen.getByText(
      "The shop turns GAIA away as a robot. GAIA is still trying.",
    ),
  ).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Retry" }));
  expect(onRetry).toHaveBeenCalledOnce();
});

it("still says it goes on trying when no reason is known", () => {
  show(blind());
  expect(screen.getByText("GAIA is still trying.")).toBeTruthy();
});

const watched = (kind: string, source: Partial<TaskWatch["source"]>) =>
  ({ kind, source }) as unknown as Parameters<typeof cadenceChoices>[0];

it.each([
  ["a page", watched("threshold", { rung: "page" }), 15],
  ["a page only a browser shows", watched("state", { rung: "browser" }), 180],
  ["a search", watched("new_items", { rung: "page", query: "news" }), 180],
  ["a site's uptime", watched("uptime", { rung: "browser" }), 1],
])(
  "never offers to check %s faster than the server allows",
  (_, watch, fastest) => {
    expect(cadenceChoices(watch)[0]).toBe(fastest);
  },
);
