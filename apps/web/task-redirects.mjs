/**
 * To-dos and workflows are tasks now, and each kept its id: an address someone
 * saved, or one in an old email, opens the task it became. Plain-js because
 * next.config.mjs (Node) imports it and cannot load TS.
 */
export function taskRedirects() {
  return [
    {
      source: "/todos",
      has: [{ type: "query", key: "todoId", value: "(?<id>[A-Za-z0-9_-]+)" }],
      destination: "/tasks/:id",
      permanent: false,
    },
    {
      source: "/workflows",
      has: [{ type: "query", key: "id", value: "(?<id>[A-Za-z0-9_-]+)" }],
      destination: "/tasks/:id",
      permanent: false,
    },
    { source: "/workflows/:id", destination: "/tasks/:id", permanent: false },
    // /todos/today, /todos/project/<id> and the like: the views the one page replaced.
    { source: "/todos/:path*", destination: "/tasks", permanent: false },
    { source: "/workflows", destination: "/tasks", permanent: false },
  ];
}
