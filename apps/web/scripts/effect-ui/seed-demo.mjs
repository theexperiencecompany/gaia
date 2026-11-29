#!/usr/bin/env node
/**
 * Seed the deterministic demo data every Effect UI app route renders from.
 *
 * Usage (from apps/web, against a running dev stack):
 *
 *   WEB_PORT=3740 API_PORT=8740 node scripts/effect-ui/seed-demo.mjs
 *
 * Or import `seedDemo` from a Playwright spec / harness. The seed is
 * idempotent: demo-owned rows are found and replaced, so a second run
 * converges to the same state and leaves a user's own rows alone.
 *
 * Demo ownership markers:
 *   projects      canonical names from demo-data.mjs
 *   workflows     titles from demo-data.mjs
 *   conversations ids prefixed `demo-seed-<user id>-`
 *   todos         references start with DEMO_MARKER
 *   notifications original_request.metadata.demo_seed_key
 */
import { mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { DEMO_MARKER, demoCoverage, demoManifest, DEMO_ROUTES } from "./demo-data.mjs";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SUMMARY_PATH = path.resolve(HERE, "../../../../.context/effect-ui-demo.json");

const DEFAULT_API = `http://localhost:${process.env.API_PORT ?? "8000"}/api/v1`;
const DEFAULT_USER = process.env.DEV_USER ?? "effect-ui@gaia.local";

const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

export async function seedDemo({
  apiBaseUrl = process.env.API_URL ?? DEFAULT_API,
  email = DEFAULT_USER,
  now = new Date(),
  writeSummary = true,
  log = () => {},
} = {}) {
  const api = apiBaseUrl.replace(/\/$/, "");
  const manifest = demoManifest({ now });

  const request = async (
    route,
    { method = "GET", body, allow = [] } = {},
  ) => {
    const response = await fetch(`${api}${route}`, {
      method,
      headers: { "content-type": "application/json", "x-dev-user": email },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const text = await response.text();
    if (!response.ok) {
      if (allow.includes(response.status)) return null;
      throw new Error(
        `${method} ${route} failed (${response.status}): ${text.slice(0, 400)}`,
      );
    }
    return text === "" ? null : JSON.parse(text);
  };

  // The unfiltered list defaults to Inbox, so both completion states are read
  // separately: that is the only filter pair that spans every project.
  const listAllTodos = async () => {
    const todos = new Map();
    for (const completed of ["false", "true"]) {
      for (let page = 1; ; page += 1) {
        const response = await request(
          `/todos?completed=${completed}&page=${page}&per_page=100`,
        );
        for (const todo of response.data) todos.set(todo.id, todo);
        if (page >= response.meta.pages) break;
      }
    }
    return [...todos.values()];
  };

  const listAllConversations = async () => {
    const conversations = new Map();
    for (let page = 1; ; page += 1) {
      const response = await request(`/conversations?page=${page}&limit=100`);
      for (const conversation of response.conversations) {
        conversations.set(conversation.conversation_id, conversation);
      }
      if (page >= response.total_pages) return [...conversations.values()];
    }
  };

  // Do not mint here: `/dev/users` can create a fresh user and detach every
  // existing fixture. The stack bootstrap owns user creation.
  const me = await request("/user/me");
  const userId = me.user_id;

  log("user", userId);

  // Projects keep their ids across runs, so a harness can reuse the project
  // route fixture without reading a fresh id every time.
  const projectIds = new Map();
  const projects = await request("/projects");
  for (const spec of manifest.projects) {
    let project = projects.find((candidate) => candidate.name === spec.name);
    if (!project) {
      project = await request("/projects", {
        method: "POST",
        body: {
          name: spec.name,
          description: spec.description,
          color: spec.color,
        },
      });
    } else if (
      project.description !== spec.description ||
      project.color !== spec.color
    ) {
      project = await request(`/projects/${project.id}`, {
        method: "PUT",
        body: { description: spec.description, color: spec.color },
      });
    }
    projectIds.set(spec.key, project.id);
  }
  log("projects", projectIds.size);

  // Workflows are replaced, because their steps and activation state are the
  // fixture. A stale step list would make the card and detail route lie.
  const workflowIds = new Map();
  const workflowTitles = new Set(manifest.workflows.map((spec) => spec.title));
  const existingWorkflows = (await request("/workflows")).workflows;
  for (const workflow of existingWorkflows) {
    if (workflowTitles.has(workflow.title)) {
      await request(`/workflows/${workflow.id}`, {
        method: "DELETE",
        allow: [404],
      });
    }
  }
  for (const spec of manifest.workflows) {
    const response = await request("/workflows", {
      method: "POST",
      body: {
        title: spec.title,
        description: spec.description,
        prompt: spec.prompt,
        trigger_config: { type: "manual", trigger_name: "manual" },
        steps: spec.steps,
        generate_immediately: false,
      },
    });
    workflowIds.set(spec.key, response.workflow.id);
  }
  log("workflows", workflowIds.size);

  // Conversations carry a deterministic id, so the delete and the messages
  // inside them are replaced rather than appended to.
  const conversationIds = new Map();
  const conversationPrefix = `demo-seed-${userId}-`;
  const existingConversations = await listAllConversations();
  for (const conversation of existingConversations) {
    if (conversation.conversation_id.startsWith(conversationPrefix)) {
      await request(`/conversations/${conversation.conversation_id}`, {
        method: "DELETE",
        allow: [404],
      });
    }
  }
  for (const spec of manifest.conversations) {
    const conversationId = `${conversationPrefix}${spec.key}`;
    await request("/conversations", {
      method: "POST",
      body: {
        conversation_id: conversationId,
        description: spec.description,
        source: "web",
        is_unread: spec.unread,
      },
    });
    const messages = spec.messages.map((message) => ({
      type: message.type,
      response: message.response,
      date: message.date,
      message_id: `demo-${spec.key}-${message.messageKey}`,
    }));
    await request(`/conversations/${conversationId}/messages`, {
      method: "PUT",
      body: { conversation_id: conversationId, messages },
    });
    if (spec.starred) {
      await request(`/conversations/${conversationId}/star`, {
        method: "PUT",
        body: { starred: true },
      });
    }
    if (spec.pinnedMessage !== undefined) {
      const pinned = messages[spec.pinnedMessage];
      await request(
        `/conversations/${conversationId}/messages/${pinned.message_id}/pin`,
        { method: "PUT", body: { pinned: true } },
      );
    }
    conversationIds.set(spec.key, conversationId);
  }
  log("conversations", conversationIds.size);

  // Todos are replaced by their marker, never by title: a title is display
  // data and may be edited by the user.
  const existingTodos = await listAllTodos();
  const demoTodoIds = existingTodos
    .filter((todo) => (todo.references ?? []).includes(DEMO_MARKER))
    .map((todo) => todo.id);
  for (let index = 0; index < demoTodoIds.length; index += 100) {
    await request("/todos/bulk", {
      method: "DELETE",
      body: demoTodoIds.slice(index, index + 100),
    });
  }
  log("todos deleted", demoTodoIds.length);

  const todoIds = new Map();
  for (const spec of manifest.todos) {
    const body = {
      title: spec.title,
      priority: spec.priority,
      labels: spec.labels,
      references: spec.references,
      completed: false,
      ...(spec.description ? { description: spec.description } : {}),
      ...(spec.projectKey ? { project_id: projectIds.get(spec.projectKey) } : {}),
      ...(spec.due_date ? { due_date: spec.due_date } : {}),
      ...(spec.scheduled_at ? { scheduled_at: spec.scheduled_at } : {}),
      ...(spec.expires_at ? { expires_at: spec.expires_at } : {}),
      ...(spec.vfsPath ? { vfs_path: spec.vfsPath } : {}),
      ...(spec.workflowKey
        ? { workflow_id: workflowIds.get(spec.workflowKey) }
        : {}),
      ...(spec.subtasks ? { subtasks: spec.subtasks } : {}),
    };
    const created = await request("/todos", { method: "POST", body });
    if (spec.completed) {
      await request(`/todos/${created.id}`, {
        method: "PUT",
        body: { completed: true },
      });
    }
    todoIds.set(spec.key, created.id);
  }
  log("todos", todoIds.size);

  await request("/dev/notifications", {
    method: "POST",
    body: { email, items: manifest.notifications },
  });
  await request("/dev/holo-card", {
    method: "POST",
    body: { email, ...manifest.profile },
  });
  log("notifications", manifest.notifications.length);

  // Read back the state a page will see. This is the check that the seed did
  // what it said, not a trust in the write responses.
  const allTodos = await listAllTodos();
  const seededTodos = allTodos.filter((todo) =>
    (todo.references ?? []).includes(DEMO_MARKER),
  );
  const seededKeys = new Set(
    seededTodos.map((todo) => todo.references?.[1]).filter(Boolean),
  );
  const missing = manifest.todos
    .map((todo) => todo.key)
    .filter((key) => !seededKeys.has(key));
  if (missing.length > 0) {
    throw new Error(`demo todos missing after seed: ${missing.join(", ")}`);
  }

  const pinned = await request("/messages/pinned");
  const expectedPins = manifest.conversations.filter(
    (conversation) => conversation.pinnedMessage !== undefined,
  ).length;
  if (pinned.results.length < expectedPins) {
    throw new Error(
      `expected at least ${expectedPins} pinned messages, got ${pinned.results.length}`,
    );
  }

  const notifications = await request("/notifications?limit=100");
  const demoNotifications = notifications.notifications.filter(
    (notification) =>
      notification.metadata?.demo_seed_key?.startsWith("demo:"),
  );
  if (demoNotifications.length !== manifest.notifications.length) {
    throw new Error(
      `expected ${manifest.notifications.length} demo notifications, got ${demoNotifications.length}`,
    );
  }

  const coverage = demoCoverage(manifest);
  const emptyRoutes = DEMO_ROUTES.filter(
    (route) =>
      route.data.some((key) => (coverage[key] ?? []).length === 0),
  );
  if (emptyRoutes.length > 0) {
    throw new Error(
      `demo manifest leaves routes empty: ${emptyRoutes
        .map((route) => route.path)
        .join(", ")}`,
    );
  }

  const projectList = [...projectIds.entries()].map(([key, id]) => ({
    key,
    id,
    name: manifest.projects.find((project) => project.key === key)?.name ?? key,
    openTodos: allTodos.filter(
      (todo) => todo.project_id === id && !todo.completed,
    ).length,
  }));
  const workflowList = [...workflowIds.entries()].map(([key, id]) => ({
    key,
    id,
    title: manifest.workflows.find((workflow) => workflow.key === key)?.title,
  }));
  const conversationList = [...conversationIds.entries()].map(([key, id]) => ({
    key,
    id,
    path: `/c/${id}`,
  }));

  const summary = {
    email,
    userId,
    generatedAt: manifest.now,
    projects: projectList,
    workflows: workflowList,
    conversations: conversationList,
    todoCounts: {
      total: seededTodos.length,
      open: seededTodos.filter((todo) => !todo.completed).length,
      completed: seededTodos.filter((todo) => todo.completed).length,
    },
    notificationCount: demoNotifications.length,
    profile: { cardId: userId, path: `/profile/${userId}`, house: manifest.profile.house },
    routes: {
      todos: DEMO_ROUTES.filter((route) => route.path.startsWith("/todos/") || route.path === "/todos").map(
        (route) => route.path,
      ),
      projectTodos: projectList.map((project) => `/todos/project/${project.id}`),
      notifications: "/notifications",
      pins: "/pins",
      workflows: "/workflows",
      workflowDetail: workflowList.map((workflow) => `/workflows/${workflow.id}`),
      chat: "/c",
      conversation: conversationList.map((conversation) => conversation.path),
      profile: `/profile/${userId}`,
    },
  };

  if (writeSummary) {
    await mkdir(path.dirname(SUMMARY_PATH), { recursive: true });
    await writeFile(SUMMARY_PATH, `${JSON.stringify(summary, null, 2)}\n`);
  }

  return summary;
}

const isMain =
  process.argv[1] !== undefined &&
  import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isMain) {
  const args = process.argv.slice(2);
  const flag = (name) => args.includes(name);
  const value = (name) => {
    const index = args.indexOf(name);
    return index === -1 ? undefined : args[index + 1];
  };

  const summary = await seedDemo({
    apiBaseUrl: value("--api"),
    email: value("--user"),
    writeSummary: !flag("--no-write"),
    log: flag("--quiet") ? () => {} : (label, count) => console.error(`  ${label}: ${count}`),
  });

  if (flag("--json")) {
    console.log(JSON.stringify(summary, null, 2));
  } else {
    console.log(
      [
        `seeded ${summary.email} (${summary.userId})`,
        `  todos ${summary.todoCounts.total} (${summary.todoCounts.open} open, ${summary.todoCounts.completed} completed)`,
        `  projects ${summary.projects.length}`,
        `  workflows ${summary.workflows.length}`,
        `  conversations ${summary.conversations.length}`,
        `  notifications ${summary.notificationCount}`,
        `  profile /profile/${summary.userId}`,
        `  manifest .context/effect-ui-demo.json`,
      ].join("\n"),
    );
  }
}
