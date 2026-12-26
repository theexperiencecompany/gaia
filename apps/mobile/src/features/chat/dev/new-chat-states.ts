import { shuffleStarterPrompts } from "@gaia/shared/chat";
import { type Moment, openingFor } from "@gaia/shared/mascot/moments";
import type { FirstStep } from "../new-chat/first-steps";
import { openSteps } from "../new-chat/first-steps";
import type { NewChatContent } from "../new-chat/useNewChat";

interface MadeUpDay {
  /** The clock on the wall. */
  at: string;
  moment?: Moment;
  steps?: readonly FirstStep[];
}

const step = (key: FirstStep["key"], done = false): FirstStep => ({
  key,
  done,
});

const WITH_GMAIL = [
  step("set_up_gaia", true),
  step("hand_over_job"),
  step("connect_calendar"),
  step("pick_brief_time"),
];
const WITHOUT_GMAIL = [
  step("set_up_gaia", true),
  step("connect_gmail"),
  step("hand_over_job"),
  step("pick_brief_time"),
];

const THURSDAY = "2026-12-24";
const at = (time: string) => `${THURSDAY}T${time}:00`;
const event = (starts: string, ends: string): Moment => ({
  kind: "event",
  title: "Design review",
  starts_at: at(starts),
  ends_at: at(ends),
});

/** Days to open a new chat on: /dev/chat?state=new-morning and so on. */
export const NEW_CHAT_STATES = {
  "new-gmail": { at: at("14:00"), steps: WITH_GMAIL },
  "new-no-gmail": { at: at("14:00"), steps: WITHOUT_GMAIL },
  "new-morning": { at: at("08:30") },
  "new-day": { at: at("14:00") },
  "new-evening": { at: at("19:00") },
  "new-friday": { at: "2026-12-25T18:00:00" },
  "new-night": { at: at("23:40") },
  "new-soon": { at: at("14:50"), moment: event("15:00", "15:45") },
  "new-meeting": { at: at("15:10"), moment: event("15:00", "16:00") },
  "new-reminder": {
    at: at("17:20"),
    moment: { kind: "reminder", title: "Pay the rent", due_at: at("18:00") },
  },
  "new-mail": {
    at: at("11:00"),
    moment: { kind: "mail", count: 3, sender: "Sam" },
  },
  "new-clear": { at: at("20:00"), moment: { kind: "all_clear" } },
} satisfies Record<string, MadeUpDay>;

export type NewChatStateName = keyof typeof NEW_CHAT_STATES;
export const isNewChatState = (
  name: string | undefined,
): name is NewChatStateName => name !== undefined && name in NEW_CHAT_STATES;

/** A new chat on a made-up day. */
export function madeUpNewChat(
  name: NewChatStateName | undefined,
  onStep: NewChatContent["onStep"],
): NewChatContent {
  const day: MadeUpDay = NEW_CHAT_STATES[name ?? "new-day"];
  const opening = openingFor(day.moment, new Date(day.at), "Ada");
  return {
    opening,
    suggestions: [
      ...opening.suggestions,
      ...shuffleStarterPrompts("founder").filter(({ prompt }) =>
        opening.suggestions.every((own) => own.prompt !== prompt),
      ),
    ],
    steps: openSteps(day.steps),
    onStep,
  };
}
