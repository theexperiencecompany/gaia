import { UiSchema } from "@effect/ui";
import type { H } from "@effect/ui/html/Html";
import { Schema } from "effect";

export const SettingsUsageModel = Schema.Struct({
  /** The hero's window; `null` follows the plan until the reader picks one. */
  heroWindow: Schema.NullOr(Schema.Literals(["day", "month"])),
  toolsPeriod: Schema.Literals(["day", "month"]),
  showAllTools: Schema.Boolean,
  dayMetric: Schema.Literals(["actions", "tokens"]),
  dayRange: Schema.Literals(["week", "month", "year"]),
  tokenLineIndex: Schema.Number,
  hoveredTrend: Schema.NullOr(Schema.Number),
  hoveredDay: Schema.NullOr(Schema.Number),
});

export type SettingsUsageModel = typeof SettingsUsageModel.Type;

export const SettingsUsageMessage = UiSchema.TaggedEnum({
  ChangedHeroWindow: { window: Schema.Literals(["day", "month"]) },
  ChangedToolsPeriod: { period: Schema.Literals(["day", "month"]) },
  PressedShowAll: {},
  PressedShowLess: {},
  ChangedDayMetric: { metric: Schema.Literals(["actions", "tokens"]) },
  ChangedDayRange: { range: Schema.Literals(["week", "month", "year"]) },
  PressedShuffle: {},
  HoveredTrend: { index: Schema.Number },
  UnhoveredTrend: {},
  HoveredDay: { index: Schema.Number },
  UnhoveredDay: {},
  RetriedUsage: {},
});

export type SettingsUsageH = H<typeof SettingsUsageMessage.Type>;

/** The message union, as the component's handlers receive it. */
export type Message = typeof SettingsUsageMessage.Type;
