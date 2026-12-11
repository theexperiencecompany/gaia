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

const seedTodos = defineTool(
  tool({
    description:
      "Create todos for the signed-in explorer account through the API, to explore the todo views with data in them. Reload the page afterwards to see them.",
    inputSchema: z.object({
      todos: z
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
    execute: async ({ todos }) => {
      for (const { title, dueInDays, priority } of todos) {
        const due =
          dueInDays === undefined
            ? undefined
            : new Date(Date.now() + dueInDays * 86_400_000).toISOString();
        const response = await fetch(apiUrl("/api/v1/todos"), {
          method: "POST",
          headers: explorerHeaders,
          body: JSON.stringify({ title, due_date: due, priority }),
        });
        if (response.status !== 201) {
          throw new Error(
            `POST /todos for "${title}": ${response.status} ${await response.text()}`,
          );
        }
      }
      return `created ${todos.length} todos`;
    },
  }),
  { mutates: true },
);

export const explorerTools = { seedTodos };
