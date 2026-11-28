import { Schema } from "effect";

/**
 * The subset of the API's TodoResponse the ported page renders. Unknown
 * fields are ignored by the decoder, so the page does not pin the whole
 * server model. Fields the row renders conditionally stay optional: an older
 * payload without them must still decode, and the row treats a missing value
 * as empty.
 */
export const Priority = Schema.Literals(["high", "medium", "low", "none"]);

export type Priority = typeof Priority.Type;

export const SubTask = Schema.Struct({
  id: Schema.String,
  title: Schema.optional(Schema.String),
  completed: Schema.Boolean,
});

export type SubTask = typeof SubTask.Type;

export const Todo = Schema.Struct({
  id: Schema.String,
  title: Schema.String,
  completed: Schema.Boolean,
  priority: Priority,
  description: Schema.optional(Schema.NullOr(Schema.String)),
  due_date: Schema.optional(Schema.NullOr(Schema.String)),
  scheduled_at: Schema.optional(Schema.NullOr(Schema.String)),
  expires_at: Schema.optional(Schema.NullOr(Schema.String)),
  labels: Schema.optional(Schema.Array(Schema.String)),
  project_id: Schema.optional(Schema.NullOr(Schema.String)),
  sub_todo_count: Schema.optional(Schema.Number),
  subtasks: Schema.optional(Schema.Array(SubTask)),
  vfs_path: Schema.optional(Schema.NullOr(Schema.String)),
  workflow_categories: Schema.optional(Schema.Array(Schema.String)),
  created_at: Schema.String,
});

export type Todo = typeof Todo.Type;

export const TodoList = Schema.Struct({
  data: Schema.Array(Todo),
});

export type TodoList = typeof TodoList.Type;

/** `ProjectResponse`: the row's project chip needs only its name and color. */
export const Project = Schema.Struct({
  id: Schema.String,
  name: Schema.String,
  color: Schema.optional(Schema.NullOr(Schema.String)),
});

export type Project = typeof Project.Type;

export const ProjectList = Schema.Array(Project);

export type ProjectList = typeof ProjectList.Type;
