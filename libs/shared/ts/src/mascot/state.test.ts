import { readFile } from "node:fs/promises";
import { gunzipSync } from "node:zlib";
import { describe, expect, it } from "vitest";
import type { ToolProgress } from "../api/generated";
import {
  applyFrame,
  type ConversationView,
  DISPLAY_STATE,
  EMPTY_CONVERSATION_VIEW,
  loadingRow,
} from "../conversation";
import {
  groupedTimeline,
  replyItem,
  stateFrame,
  userItem,
} from "../conversation/testing";
import {
  activityOf,
  appInHand,
  endingOf,
  MASCOT_STATES,
  stateForTool,
} from "./state";

const running = (tool_name: string, tool_category = ""): ToolProgress => ({
  tool_name,
  tool_category,
  message: "",
  show_category: false,
  icon_url: null,
  integration_name: null,
});

describe("stateForTool", () => {
  it.each([
    ["web_search_tool", "search", "searching"],
    ["GMAIL_FETCH_EMAILS", "gmail", "email"],
    ["GMAIL_SEND_EMAIL", "gmail", "sending"],
    ["GMAIL_CREATE_EMAIL_DRAFT", "gmail", "writing"],
    ["GMAIL_SEND_DRAFT", "gmail", "sending"],
    ["GOOGLECALENDAR_CREATE_EVENT", "googlecalendar", "scheduling"],
    ["NOTION_FETCH_DATA", "notion", "reading"],
    ["NOTION_CREATE_PAGE", "notion", "writing"],
    ["TWITTER_CREATION_OF_A_POST", "twitter", "posting"],
    ["bash", "development", "coding"],
    ["get_weather", "weather", "weather"],
    ["create_tasks", "tasks", "checklist"],
    ["start_task_when", "tasks", "automating"],
  ])("%s is %s's %s", (name, category, state) => {
    expect(stateForTool(running(name, category))).toBe(state);
  });

  it("knows an app by its tool's name when the category does not say", () => {
    expect(stateForTool(running("SLACK_SEND_MESSAGE"))).toBe("chatting");
  });

  it("falls back to the category, then to thinking", () => {
    expect(stateForTool(running("something_new", "tasks"))).toBe("checklist");
    expect(stateForTool(running("something_new", "elsewhere"))).toBe(
      "thinking",
    );
  });
});

describe("appInHand", () => {
  it("is the logo of an app whose act is a generic one", () => {
    expect(appInHand(running("NOTION_FETCH_DATA", "notion"))).toMatch(/notion/);
    expect(appInHand(running("SLACK_SEND_MESSAGE"))).toMatch(/slack/);
  });

  it("is nothing when the act says it already, or there is no app", () => {
    expect(appInHand(running("GMAIL_SEND_EMAIL", "gmail"))).toBeUndefined();
    expect(appInHand(running("bash", "development"))).toBeUndefined();
  });
});

/** A conversation with GAIA answering, its reply's timeline as given. */
function busyWith(
  timeline: ReturnType<typeof groupedTimeline>,
  bubbles: string[] = [],
): ConversationView {
  const display = stateFrame(1, DISPLAY_STATE.WORKING);
  const outcome = applyFrame(EMPTY_CONVERSATION_VIEW, display);
  if (outcome.status !== "applied") throw new Error(outcome.status);
  return {
    ...outcome.view,
    drafts: [
      {
        attemptId: "a1",
        replyId: "r1",
        nextIndex: 1,
        content: { bubbles, tool_data: [], timeline, follow_up_actions: [] },
      },
    ],
  };
}

const act = (view: ConversationView) => activityOf(view, loadingRow(view));

describe("activityOf", () => {
  it("rests while the server says nothing is happening", () => {
    expect(act(EMPTY_CONVERSATION_VIEW)).toEqual({ state: "idle" });
  });

  it("acts out the tool the server names, under the sky its weather card reports", () => {
    const timeline = {
      ...groupedTimeline([
        {
          tool_name: "weather_data",
          data: { weather: [{ main: "Snow" }], wind: { speed: 2 } },
        },
      ]),
      progress: running("get_weather", "weather"),
    };
    expect(act(busyWith(timeline))).toMatchObject({
      state: "weather",
      sky: "snow",
    });
  });

  it.each([
    [{ weather: [{ main: "Clear" }], wind: { speed: 3 } }, "sunny"],
    [{ weather: [{ main: "Clear" }], wind: { speed: 14 } }, "windy"],
    [{ weather: [{ main: "Rain" }], wind: { speed: 14 } }, "rain"],
    [{ weather: [{ main: "Thunderstorm" }] }, "storm"],
    [{ weather: [{ main: "Mist" }] }, "cloudy"],
    [{ weather: [] }, undefined],
  ])("reads the sky of %j as %s", (data, sky) => {
    const timeline = {
      ...groupedTimeline([{ tool_name: "weather_data", data }]),
      progress: running("get_weather", "weather"),
    };
    expect(act(busyWith(timeline)).sky).toBe(sky);
  });

  it("lands the calendar on the event's own day, whatever the time zone", () => {
    const timeline = {
      ...groupedTimeline([
        {
          tool_name: "calendar_fetch_data",
          data: { start_time: "2026-12-24T23:30:00-08:00" },
        },
      ]),
      progress: running("GOOGLECALENDAR_FIND_EVENT", "googlecalendar"),
    };
    expect(act(busyWith(timeline))).toMatchObject({
      state: "scheduling",
      date: { day: 24, month: "DEC" },
    });
  });

  it("writes once its words arrive, and thinks before them", () => {
    const quiet = { steps: [], cards: [], progress: null };
    expect(act(busyWith(quiet)).state).toBe("thinking");
    expect(act(busyWith(quiet, ["Here"])).state).toBe("writing");
  });

  it("asks for the user while an approval waits, over any tool", () => {
    const view = {
      ...busyWith({
        steps: [],
        cards: [],
        progress: running("GMAIL_SEND_EMAIL", "gmail"),
      }),
      display: DISPLAY_STATE.AWAITING_APPROVAL,
    };
    expect(act(view)).toEqual({ state: "needsYou" });
  });
});

describe("endingOf", () => {
  const endingWith = (outcome: string) =>
    endingOf({
      ...EMPTY_CONVERSATION_VIEW,
      items: [userItem("u1", 1), replyItem("r1", 2, "ok", outcome)],
    });

  it("is done after an answer and stuck after a failure", () => {
    expect(endingWith("answered")).toBe("done");
    expect(endingWith("failed")).toBe("stuck");
  });
});

it("only names states the animated file has", async () => {
  const file = gunzipSync(
    await readFile(new URL("../sign-in/gaia.riv.gz", import.meta.url)),
  );
  const missing = MASCOT_STATES.filter((state) => !file.includes(state));
  expect(missing).toEqual([]);
});
