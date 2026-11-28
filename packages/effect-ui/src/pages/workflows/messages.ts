import { UiSchema, type View } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

export const WorkflowsMessage = UiSchema.TaggedEnum({
  PressedTryAgain: {},
  SelectedCategory: { category: Schema.String },
});

export type WorkflowsH = H<typeof WorkflowsMessage.Type>;

/** A child of the workflows page, for helpers that take rendered content. */
export type WorkflowsChild = View.Input<typeof WorkflowsMessage.Type, never>;
