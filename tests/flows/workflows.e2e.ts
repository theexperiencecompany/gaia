import { test } from "@e2e-dev/web";
import { expect } from "e2e";
import { apiUrl } from "../support/flows/api";

const CREATE_TITLE = `E2E workflow ${Date.now()}`;
const RUN_TITLE = `E2E run ${Date.now()}`;
const RUN_MARKER = `WORKFLOW_RUN_${Date.now()}`;

interface WorkflowSummary {
  id: string;
  title: string;
}

interface RunnableWorkflow {
  id: string;
  title: string;
  marker: string;
}

const cleanupCreatedWorkflow = test.extend<{
  cleanupCreatedWorkflow: undefined;
}>({
  cleanupCreatedWorkflow: [
    async ({ request }, use) => {
      try {
        await use();
      } finally {
        const response = await request.get(apiUrl("/api/v1/workflows"));
        if (response.status >= 200 && response.status < 300) {
          const { workflows } = (await response.json()) as {
            workflows: WorkflowSummary[];
          };
          for (const workflow of workflows) {
            if (workflow.title === CREATE_TITLE) {
              await request.delete(apiUrl(`/api/v1/workflows/${workflow.id}`));
            }
          }
        }
      }
    },
    { auto: true },
  ],
});

const withRunnableWorkflow = test.extend<{ runnable: RunnableWorkflow }>({
  runnable: async ({ browser, request }, use) => {
    const response = await request.post(apiUrl("/api/v1/workflows"), {
      json: {
        title: RUN_TITLE,
        prompt: `Reply with [[say:${RUN_MARKER}]].`,
        trigger_config: { type: "manual", enabled: true },
        delivery: "silent",
        steps: [
          {
            id: "step-1",
            title: "Say the marker",
            category: "general",
            description: "Reply with the marker exactly.",
          },
        ],
      },
    });
    if (response.status < 200 || response.status >= 300) {
      throw new Error(
        `runnable workflow create failed: ${response.status} ${await response.text()}`,
      );
    }
    const { workflow } = (await response.json()) as {
      workflow: { id: string };
    };

    try {
      await use({ id: workflow.id, title: RUN_TITLE, marker: RUN_MARKER });
    } finally {
      const pageUrl = await browser.url().catch(() => "");
      const conversationId = /\/c\/([^/?#]+)/.exec(pageUrl)?.[1];
      if (conversationId) {
        await request.delete(apiUrl(`/api/v1/conversations/${conversationId}`));
      }
      await request.delete(apiUrl(`/api/v1/workflows/${workflow.id}`));
    }
  },
});

test.describe("workflows", () => {
  cleanupCreatedWorkflow(
    "creates a workflow and still lists it after a reload",
    async ({ app, browser, screen }) => {
      await app.open("/workflows");
      await screen.getByRole("button", "Create New Workflow").tap();
      await screen.getByPlaceholder("Name your workflow").fill(CREATE_TITLE);
      // The Tiptap instructions editor has no accessible name; its
      // contenteditable surface is the only stable hook.
      await browser
        .locator('[contenteditable="true"]')
        .fill("Reply with a short confirmation that the workflow exists.");
      await screen.getByRole("button", "Tell me now").tap();
      await screen.getByRole("button", "Create Workflow").tap();
      await screen
        .getByRole("heading", { name: CREATE_TITLE })
        .waitFor({ timeout: 60_000 });

      await browser.reload();

      await expect(
        screen.getByRole("heading", { name: CREATE_TITLE }),
      ).toBeVisible();
    },
  );

  withRunnableWorkflow(
    "runs a workflow and shows the scripted result in chat",
    async ({ app, screen, runnable }) => {
      await app.open(`/workflows?id=${runnable.id}`);
      const run = screen.getByRole("button", "Run");
      await run.waitFor({ timeout: 60_000 });

      await run.tap();
      await screen
        .getByRole("button", "Stop generation")
        .waitFor({ state: "hidden" });

      await expect(
        screen.getByRole("button", { name: runnable.title }),
      ).toBeVisible();
      await expect(
        screen.getByText(runnable.marker, { exact: true }),
      ).toBeVisible();
    },
  );
});
