import { tool } from "ai";
import { defineTool } from "e2e/agent";
import { z } from "zod";
import { apiUrl } from "./flows/api";

/** The one account `e2e explore` signs in as; its setup recreates it on every run. */
export const EXPLORER_EMAIL = "explorer@example.test";
export const EXPLORER_SESSION = "explorer";

const explorerHeaders = {
  "X-Dev-User": EXPLORER_EMAIL,
  "content-type": "application/json",
};

const seedTasks = defineTool(
  tool({
    description:
      "Create to-dos for the signed-in explorer account through the API, to explore the Tasks page with data in it. Reload the page afterwards to see them.",
    inputSchema: z.object({
      tasks: z
        .array(
          z.object({
            title: z.string().min(1).max(200),
            dueInDays: z
              .number()
              .int()
              .optional()
              .describe("Days from now; negative for overdue, omit for none"),
            priority: z.enum(["high", "medium", "low", "none"]).optional(),
          }),
        )
        .min(1)
        .max(20),
    }),
    execute: async ({ tasks }) => {
      for (const { title, dueInDays, priority } of tasks) {
        const due =
          dueInDays === undefined
            ? undefined
            : {
                on: new Date(Date.now() + dueInDays * 86_400_000)
                  .toISOString()
                  .slice(0, 10),
              };
        const response = await fetch(apiUrl("/api/v1/tasks"), {
          method: "POST",
          headers: explorerHeaders,
          body: JSON.stringify({ title, due, priority }),
        });
        if (response.status !== 201) {
          throw new Error(
            `POST /tasks for "${title}": ${response.status} ${await response.text()}`,
          );
        }
      }
      return `created ${tasks.length} to-dos`;
    },
  }),
  { mutates: true },
);

export const explorerTools = { seedTasks };
