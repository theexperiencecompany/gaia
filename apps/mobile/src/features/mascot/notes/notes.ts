import { ApiError } from "@gaia/shared/api/apiError";
import type { NoteWords } from "./GaiaNote";

/** Every screen with nothing on it, in GAIA's words. It only promises what the app does. */
export const NOTES = {
  noChats: {
    activity: { state: "idle", mood: "happy" },
    title: "No chats yet",
    line: "Tell me something and it lands here.",
  },
  noApps: {
    activity: { state: "connecting" },
    title: "I can't see your apps yet",
    line: "Connect one and I can start helping with it.",
  },
  noConnectedApps: {
    activity: { state: "connecting" },
    title: "Nothing uses me yet",
    line: "Apps you let in show up here.",
  },
  noMemories: {
    activity: { state: "remembering" },
    title: "I don't know much yet",
    line: "I remember what matters as we talk.",
  },
  failed: {
    activity: { state: "stuck" },
    title: "That didn't load",
    line: "It could be your connection, or me.",
  },
  unreachable: {
    activity: { state: "stuck" },
    title: "I can't get through",
    line: "Check your connection, then try again.",
  },
  broke: {
    activity: { state: "stuck" },
    title: "That didn't work",
    line: "It's on my side, not yours.",
  },
} as const satisfies Record<string, NoteWords>;

/** Nothing found for what they typed; the line names another way to find it. */
export const nothingCalled = (query: string, line: string): NoteWords => ({
  activity: { state: "nothing" },
  title: `Nothing called "${query.trim()}"`,
  line,
});

/** What to say about something that did not load: the phone never reached GAIA, or GAIA answered with an error. */
export function failureNote(error: unknown): NoteWords {
  if (!(error instanceof ApiError)) return NOTES.failed;
  return error.status === 0 ? NOTES.unreachable : NOTES.broke;
}
