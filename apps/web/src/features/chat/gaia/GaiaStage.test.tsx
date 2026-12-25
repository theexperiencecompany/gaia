// @vitest-environment jsdom
import { DISPLAY_STATE } from "@shared/conversation";
import {
  insertFrame,
  replyItem,
  stateFrame,
  userItem,
} from "@shared/conversation/testing";
import type { HandsFullActivity } from "@shared/sign-in/mascot.types";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useChatStore } from "@/stores/chatStore";
import { useLiveConversationStore } from "../live/liveConversationStore";

vi.mock("@/features/mascot/hooks/useMascot", () => ({
  useMascot: () => ({ name: "Pip", skin: "gaia", eye_style: "smooth" }),
}));
vi.mock("@/features/mascot/components/Mascot", () => ({
  Mascot: ({
    activity,
    pokeLabel,
  }: {
    activity: HandsFullActivity;
    pokeLabel?: string;
  }) => (
    <div data-testid="gaia" data-poke={pokeLabel}>
      {activity.state}
    </div>
  ),
}));

import { GaiaSlot } from "./GaiaSlot";
import { GaiaStage } from "./GaiaStage";
import type { SlotName } from "./slots.types";

const CONVERSATION = "conv-1";
const ASLEEP = { activity: { state: "asleep" } } as const;

const chat = (...places: SlotName[]) => (
  <GaiaStage>
    {places.map((name) => (
      <GaiaSlot
        key={name}
        name={name}
        act={name === "hero" ? ASLEEP : undefined}
      />
    ))}
  </GaiaStage>
);
const placeOfGaia = () =>
  screen.getByTestId("gaia").closest<HTMLElement>("[data-testid^=gaia-slot-]")
    ?.dataset.testid;
const feed = (...frames: Parameters<typeof insertFrame>[0][]) =>
  frames.map((item) => insertFrame(item));

beforeEach(() => {
  useLiveConversationStore.setState({ conversations: {} });
  useChatStore.setState({ activeConversationId: CONVERSATION });
});
afterEach(cleanup);

it("is one GAIA that goes from place to place, never made anew", () => {
  const { rerender } = render(chat("hero"));
  const gaia = screen.getByTestId("gaia");
  expect(placeOfGaia()).toBe("gaia-slot-hero");
  rerender(chat("reply", "work"));
  expect(placeOfGaia()).toBe("gaia-slot-work");
  rerender(chat("reply"));
  expect(placeOfGaia()).toBe("gaia-slot-reply");
  expect(screen.getByTestId("gaia")).toBe(gaia);
});

it("does what a new chat opens on there, and what the server says in a conversation", () => {
  const { rerender } = render(chat("hero"));
  expect(screen.getByTestId("gaia").textContent).toBe("asleep");
  rerender(chat("work"));
  act(() => {
    useLiveConversationStore
      .getState()
      .applyFrames(CONVERSATION, [
        ...feed(userItem("m1", 1, "hello")),
        stateFrame(1, DISPLAY_STATE.THINKING),
      ]);
  });
  expect(screen.getByTestId("gaia").textContent).toBe("thinking");
  act(() => {
    useLiveConversationStore
      .getState()
      .applyFrames(CONVERSATION, [
        ...feed(replyItem("r1", 2, "", "failed")),
        stateFrame(2, DISPLAY_STATE.IDLE),
      ]);
  });
  expect(screen.getByTestId("gaia").textContent).toBe("stuck");
});

it("can be poked beside a message, but not while it works", () => {
  const { rerender } = render(chat("work"));
  expect(screen.getByTestId("gaia").dataset.poke).toBeUndefined();
  rerender(chat("reply"));
  expect(screen.getByTestId("gaia").dataset.poke).toBe("Say hi to Pip");
});
