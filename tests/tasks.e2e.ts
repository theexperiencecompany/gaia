import { expect } from "e2e";
import { test } from "./support/fixtures";
import { apiUrl } from "./support/flows/api";

interface StoredTask {
  completed_at: string | null;
}

test.describe("tasks", () => {
  test("deletes a to-do and leaves its neighbor", async ({
    app,
    screen,
    task,
  }) => {
    await app.open("/tasks");
    const target = screen.getByRole("button", `Open ${task.title}`);
    const neighbor = screen.getByRole("button", `Open ${task.neighborTitle}`);
    await neighbor.waitFor();

    await target.tap();
    await screen.getByRole("button", "Task actions").tap();
    await screen.getByRole("menuitem", "Delete").tap();
    await expect(target).toHaveCount(0);

    // Reopened: the deletion is the server's, not just this render's state.
    await app.open("/tasks");
    await expect(neighbor).toBeVisible();
    await expect(target).toHaveCount(0);
  });

  test("ticking a to-do keeps it ticked and leaves its neighbor open", async ({
    account,
    app,
    request,
    screen,
    task,
  }) => {
    await app.open("/tasks");
    await screen.getByRole("checkbox", `Complete ${task.title}`).tap();
    await expect(
      screen.getByRole("checkbox", `Reopen ${task.title}`),
    ).toBeVisible();

    const read = async (id: string) => {
      const response = await request.get(apiUrl(`/api/v1/tasks/${id}`), {
        headers: account.headers,
      });
      return (await response.json<StoredTask>()).completed_at;
    };
    await expect.poll(() => read(task.id)).not.toBeNull();
    expect(await read(task.neighborId)).toBeNull();
    await expect(
      screen.getByRole("checkbox", `Complete ${task.neighborTitle}`),
    ).toBeVisible();
  });

  test("a to-do ticked in its panel can be reopened from that panel", async ({
    account,
    app,
    request,
    screen,
    task,
  }) => {
    await app.open("/tasks");
    await screen.getByRole("button", `Open ${task.title}`).tap();
    await screen.getByRole("checkbox", "Mark done").tap();
    await screen.getByRole("checkbox", "Reopen").tap();

    await expect(screen.getByRole("checkbox", "Mark done")).toBeVisible();
    await expect
      .poll(async () => {
        const response = await request.get(apiUrl(`/api/v1/tasks/${task.id}`), {
          headers: account.headers,
        });
        return (await response.json<StoredTask>()).completed_at;
      })
      .toBeNull();
  });

  test("the address of a task opens it beside the list", async ({
    app,
    screen,
    task,
  }) => {
    await app.open(`/tasks/${task.id}`);

    await expect(screen.getByRole("textbox", "Title")).toHaveValue(task.title);
    await expect(
      screen.getByRole("button", `Open ${task.neighborTitle}`),
    ).toBeVisible();
  });
});
