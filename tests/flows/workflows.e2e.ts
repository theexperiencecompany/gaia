import type { WorkflowListResponse } from "@gaia/shared/api/generated";
import { expect } from "e2e";
import { test } from "../support/fixtures";
import { apiUrl } from "../support/flows/api";
import { SIM_ENABLED } from "../support/harness";

const CREATE_TITLE = "Weekly status digest";
const RUN_TITLE = "Say the marker";
const RUN_MARKER = "WORKFLOW_RUN_MARKER";

interface RunnableWorkflow {
  id: string;
  title: string;
  marker: string;
}

const cleanupCreatedWorkflow = test.extend<{
  cleanupCreatedWorkflow: undefined;
}>({
  cleanupCreatedWorkflow: [
    async ({ account, request }, use) => {
      try {
        await use(undefined);
      } finally {
        const response = await request.get(apiUrl("/api/v1/workflows"), {
          headers: account.headers,
        });
        if (response.status >= 200 && response.status < 300) {
          const { workflows } = (await response.json()) as WorkflowListResponse;
          for (const workflow of workflows) {
            if (workflow.title === CREATE_TITLE) {
              await request.delete(apiUrl(`/api/v1/workflows/${workflow.id}`), {
                headers: account.headers,
              });
            }
          }
        }
      }
    },
    { auto: true },
  ],
});

const withRunnableWorkflow = test.extend<{ runnable: RunnableWorkflow }>({
  runnable: async ({ account, request }, use) => {
    const response = await request.post(apiUrl("/api/v1/workflows"), {
      headers: account.headers,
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
      // The run's conversation goes with the account; the workflow does not.
      await request.delete(apiUrl(`/api/v1/workflows/${workflow.id}`), {
        headers: account.headers,
      });
    }
  },
});

test.describe("workflows", () => {
  cleanupCreatedWorkflow(
    "creates a workflow and still lists it after a reload",
    async ({ agent, app, browser, screen }) => {
      await app.open("/workflows");

      await agent.act(
        "Create a new workflow named {title} with the instructions {instructions}, choose Tell me now, and create it.",
        {
          params: {
            title: CREATE_TITLE,
            instructions:
              "Reply with a short confirmation that the workflow exists.",
          },
        },
      );
      await screen
        .getByRole("heading", { name: CREATE_TITLE })
        .waitFor({ timeout: 60_000 });

      await browser.reload();

      await expect(
        screen.getByRole("heading", { name: CREATE_TITLE }),
      ).toBeVisible();
    },
  );
});

test.describe("workflows: scripted run", {
  skip: SIM_ENABLED
    ? false
    : "Requires the sim stack (`mise dev --sim`, E2E_SIM=1).",
}, () => {
  withRunnableWorkflow(
    "runs a workflow and shows the scripted result in chat",
    async ({ agent, app, screen, runnable }) => {
      await app.open(`/workflows?id=${runnable.id}`);
      await screen.getByRole("button", "Run").waitFor({ timeout: 60_000 });

      await agent.act("Run this workflow.");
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
