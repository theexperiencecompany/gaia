import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";
import { seedDemo } from "../../scripts/effect-ui/seed-demo.mjs";
import { API_BASE_URL, DEV_USER } from "../harness";

const HEADER = "div.flex.w-full.items-center.justify-between";
const TASK_COUNT = "span.text-sm.text-zinc-400";

const NOISE = [
  "posthog",
  "PostHog",
  "localhost:4747",
  "favicon",
  "Download the React DevTools",
  "Fast Refresh",
  "Failed to load resource",
  "net::ERR_",
  "desktop/releases/latest",
  "Failed to resolve latest desktop release",
  "Could not reach GitHub",
];

const isNoise = (text: string) => NOISE.some((needle) => text.includes(needle));

/**
 * The Effect UI Todos list must look and behave like the React route. The
 * pixel diff lives in scripts/effect-ui/visual-parity.mjs; this spec proves
 * the interaction and the accessible surface on a todo it owns, so it never
 * races the shared seed fixture.
 */
test.describe("Effect UI todos", () => {
  test.describe.configure({ mode: "serial" });

  let demo: Awaited<ReturnType<typeof seedDemo>>;

  test.beforeAll(async () => {
    demo = await seedDemo({
      apiBaseUrl: API_BASE_URL,
      email: DEV_USER,
      writeSummary: false,
    });
  });

  test("completed route keeps the React header's count", async ({
    page,
    context,
  }) => {
    await context.addCookies([
      {
        name: "dev_bypass_user",
        value: DEV_USER,
        domain: "localhost",
        path: "/",
      },
    ]);

    const headerCount = async (url: string): Promise<string> => {
      await page.goto(url);
      await expect(page.locator("[data-index]").first()).toBeVisible();
      const count = page.locator(HEADER).first().locator(TASK_COUNT).first();
      // The React header reads the shared counts query; wait for it to settle
      // instead of racing the first "0 tasks" paint.
      await expect(count).toHaveText(/^[1-9]\d* tasks?$/, {
        timeout: 15_000,
      });
      return (await count.textContent()) ?? "";
    };

    const react = await headerCount("/todos/completed");
    const effect = await headerCount("/todos/completed?effect=1");

    expect(effect).toBe(react);
    expect(effect).toMatch(/^\d+ tasks?$/);
  });

  test("project route shows the seeded project on desktop and mobile", async ({
    page,
    context,
  }) => {
    await context.addCookies([
      {
        name: "dev_bypass_user",
        value: DEV_USER,
        domain: "localhost",
        path: "/",
      },
    ]);

    const project = demo.projects.find(
      (candidate) => candidate.key === "launch",
    );
    expect(project, "demo seed returned the launch project").toBeTruthy();

    const assertProject = async (): Promise<void> => {
      await expect(page.locator("[data-index]").first()).toBeVisible({
        timeout: 60_000,
      });
      await expect(page.locator(HEADER).first()).toContainText(project!.name);
      const rows = await page.locator("[data-index]").count();
      const count = await page
        .locator(HEADER)
        .first()
        .locator(TASK_COUNT)
        .first()
        .innerText();
      expect(count).toBe(`${rows} ${rows === 1 ? "task" : "tasks"}`);
    };

    await page.goto(`/todos/project/${project!.id}?effect=1`);
    await assertProject();

    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await assertProject();
  });

  test("toggles a todo and persists it", async ({ page }) => {
    const title = `Effect UI toggle ${Date.now()}`;
    const created = await page.request.post(`${API_BASE_URL}/todos`, {
      data: { title },
    });
    expect(created.ok()).toBeTruthy();
    const todo = (await created.json()) as { id: string };

    try {
      const consoleErrors: string[] = [];
      const failedApi: string[] = [];
      page.on("pageerror", (error) => consoleErrors.push(error.message));
      page.on("console", (message) => {
        if (message.type() === "error" && !isNoise(message.text())) {
          consoleErrors.push(message.text());
        }
      });
      page.on("response", (response) => {
        if (
          response.url().includes("/api/v1/todos") &&
          response.status() >= 400
        ) {
          failedApi.push(`${response.status()} ${response.url()}`);
        }
      });

      await page.goto("/todos?effect=1");

      const row = page.locator("[data-index]").filter({ hasText: title });
      await expect(row).toBeVisible();

      const checkbox = page.getByRole("checkbox", {
        name: `Toggle ${title}`,
      });
      await checkbox.check();

      // The default list is `completed=false`, so a completed task leaves it.
      await expect(
        page.locator("[data-index]").filter({ hasText: title }),
      ).toHaveCount(0);

      await page.reload();
      await expect(
        page.locator("[data-index]").filter({ hasText: title }),
      ).toHaveCount(0);

      // The list refetches after the reload; axe must scan the settled rows,
      // not the low-contrast transient "Loading tasks…" placeholder.
      await expect(page.getByText("Loading tasks…")).toHaveCount(0);
      await expect(page.locator("[data-index]").first()).toBeVisible();

      expect(consoleErrors, consoleErrors.join("\n")).toEqual([]);
      expect(failedApi, failedApi.join("\n")).toEqual([]);

      const accessibility = await new AxeBuilder({ page })
        .include("[data-effect-ui-root]")
        .analyze();
      // Color contrast is the React page's own baseline (the routes spec
      // tracks it separately); any other violation is this port's to fix.
      const unexpected = accessibility.violations.filter(
        (violation) => violation.id !== "color-contrast",
      );
      expect(unexpected).toEqual([]);
    } finally {
      // Best-effort cleanup. The next run's global setup resets the dev user;
      // a cleanup failure must not turn a passing interaction into a red test.
      await page.request
        .delete(`${API_BASE_URL}/todos/${todo.id}`)
        .catch(() => undefined);
    }
  });
});
