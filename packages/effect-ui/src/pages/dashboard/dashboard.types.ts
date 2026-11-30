import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

export const DASHBOARD_CONVERSATIONS = Schema.Array(
  Schema.Struct({
    conversation_id: Schema.String,
    title: Schema.String,
    description: Schema.String,
    starred: Schema.Boolean,
    is_system_generated: Schema.Boolean,
    updated_at: Schema.String,
    messageCount: Schema.Number,
  }),
);

export const DashboardMessage = UiSchema.TaggedEnum({
  RequestedToggle: { id: Schema.String, completed: Schema.Boolean },
  ToggledTodo: {},
  FailedToggle: { message: Schema.String },
  Opened: {},
});

export type DashboardH = H<typeof DashboardMessage.Type>;
