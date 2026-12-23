import type { TaskListResponse } from "@gaia/shared/api/generated";
import { expect } from "e2e";
import { test } from "../support/fixtures";
import { apiUrl } from "../support/flows/api";
import { SIM_ENABLED } from "../support/harness";

const RUN_TITLE = "Say the marker";
const RUN_MARKER = "TASK_RUN_MARKER";
const RUN_MS = 90_000;

test.describe("tasks GAIA does", () => {
  test("a sentence becomes a repeating task of GAIA's that is still there after a reload", async ({
    account,
    app,
    browser,
    request,
    screen,
  }) => {
    await app.open("/tasks");
    await screen.getByRole("button", "New task").tap();
    await screen
      .getByRole("textbox", "What needs doing")
      .fill("Every weekday at 8am, summarise the news");
    await screen.getByRole("button", "Hand to GAIA").tap();
    await screen.getByRole("textbox", "Title").waitFor();

    await browser.reload();
    await expect(
      screen.getByRole("button", { name: /^Open Summari[sz]e the news/i }),
    ).toBeVisible();
    const listed = await request.get(apiUrl("/api/v1/tasks"), {
      headers: account.headers,
    });
    const { tasks } = await listed.json<TaskListResponse>();
    expect(
      tasks.map((task) => [task.assignee, task.triggers.map((t) => t.cron)]),
    ).toEqual([["gaia", ["0 8 * * 1-5"]]]);
  });

  test("Run now does the task and shows its result on the task", {
    skip: SIM_ENABLED
      ? false
      : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
    timeout: 2 * RUN_MS,
  }, async ({ account, app, request, screen }) => {
    const made = await request.post(apiUrl("/api/v1/tasks"), {
      headers: account.headers,
      json: {
        title: RUN_TITLE,
        body: `[[tool:list_tasks {}]] [[say:${RUN_MARKER}]]`,
        assignee: "gaia",
        triggers: [{ kind: "schedule", cron: "0 8 1 1 *" }],
        delivery: "silent",
      },
    });
    expect(made.status).toBe(201);
    const { id } = await made.json<{ id: string }>();

    await app.open(`/tasks/${id}`);
    await screen.getByRole("button", "Run now").tap();
    await screen
      .getByRole("button", { name: /^Runs/ })
      .waitFor({ timeout: RUN_MS });
    await screen.getByRole("button", { name: /^Runs/ }).tap();

    await expect(
      screen.getByRole("button", { name: RUN_MARKER, exact: false }),
      "the finished run reaches the open panel without a reload",
    ).toBeVisible({ timeout: RUN_MS });
  });
});
