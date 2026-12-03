import { randomUUID } from "node:crypto";
import { test as base } from "@e2e-dev/web";
import { type APIRequest, expect } from "e2e";

/**
 * The API the web app talks to. `.env.worktree` sets both variables; the
 * fallback keeps a bare `mise dev` on the API's default port working.
 */
const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ??
  `http://localhost:${process.env.API_PORT ?? "8000"}/api/v1/`
).replace(/\/$/, "");

/** Prefix on every record this suite creates, so leftovers are identifiable. */
const TODO_MARKER = "e2e fixture todo";

export type FixtureTodo = {
  /** The record the test acts on. */
  id: string;
  /** The unique title of the todo the test acts on. */
  title: string;
  /** A newer todo the test must leave alone; the newest-first list shows it above `title`. */
  neighborId: string;
  neighborTitle: string;
};

type CreatedTodo = { id: string; title: string };

async function createTodo(
  request: APIRequest,
  headers: Record<string, string> | undefined,
  title: string,
): Promise<CreatedTodo> {
  const response = await request.post(`${API_BASE}/todos`, {
    json: { title },
    headers,
  });
  // Capture the id before asserting the status so a surprising response still
  // leaves something teardown can delete.
  const body =
    response.status >= 200 && response.status < 300
      ? await response.json<{ id?: unknown }>()
      : undefined;
  expect(response.status).toBe(201);
  if (typeof body?.id !== "string") {
    throw new Error(`POST /todos returned no id: ${JSON.stringify(body)}`);
  }
  return { id: body.id, title };
}

async function deleteTodo(
  request: APIRequest,
  headers: Record<string, string> | undefined,
  id: string,
): Promise<void> {
  // 404 means a test already deleted the record; teardown must accept that.
  const response = await request.delete(`${API_BASE}/todos/${id}`, { headers });
  expect([204, 404]).toContain(response.status);
}

export const test = base.extend<{ todo: FixtureTodo }>({
  todo: async ({ app, browser, request }, use) => {
    // `request` sends no browser cookies; forward them so the fixture writes as
    // the user the test's page is signed in as, not the bypass default.
    const cookies = await browser.cookies(app.baseUrl);
    const headers =
      cookies.length > 0
        ? {
            cookie: cookies
              .map((cookie) => `${cookie.name}=${cookie.value}`)
              .join("; "),
          }
        : undefined;

    const created: CreatedTodo[] = [];
    try {
      const todo = await createTodo(
        request,
        headers,
        `${TODO_MARKER} ${randomUUID()}`,
      );
      created.push(todo);
      // Created second, so it is the first row in this newest-first list: a
      // delete that always removes row one cannot pass the test that uses it.
      const neighbor = await createTodo(
        request,
        headers,
        `${TODO_MARKER} neighbor ${randomUUID()}`,
      );
      created.push(neighbor);

      await use({
        id: todo.id,
        title: todo.title,
        neighborId: neighbor.id,
        neighborTitle: neighbor.title,
      });
    } finally {
      for (const todo of created.reverse()) {
        await deleteTodo(request, headers, todo.id);
      }
    }
  },
});
