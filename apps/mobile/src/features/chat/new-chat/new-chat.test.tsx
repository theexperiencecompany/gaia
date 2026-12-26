import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { madeUpNewChat, type NewChatStateName } from "../dev/new-chat-states";
import { SlotsProvider } from "../gaia/slots";
import { openSteps } from "./first-steps";
import { NewChatPage } from "./NewChatPage";
import { useNewChat } from "./useNewChat";

const still = { get: () => 0, set: () => undefined } as never;
const FOOTER = { height: still, lift: still, rest: 0 };
const onStep = vi.fn();
const onSuggestion = vi.fn();
const seen = { mood: undefined as string | undefined, looksDown: false };

function Page({
  content,
  draft,
}: {
  content: ReturnType<typeof madeUpNewChat>;
  draft: string;
}) {
  const chat = useNewChat(content, draft, true);
  seen.mood = chat.act.activity.mood;
  seen.looksDown = (chat.act.gaze?.y ?? 0) > 0;
  return (
    <SlotsProvider value={() => () => undefined}>
      <NewChatPage
        chat={chat}
        footerSpace={FOOTER}
        onSuggestion={onSuggestion}
      />
    </SlotsProvider>
  );
}

function open(name: NewChatStateName) {
  const content = madeUpNewChat(name, onStep);
  const { rerender } = render(<Page content={content} draft="" />);
  return (draft: string) => rerender(<Page content={content} draft={draft} />);
}

const lines = () =>
  [0, 1, 2].map((n) => screen.getByTestId(`suggestion-${n}`).textContent);
const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
  onStep.mockClear();
  onSuggestion.mockClear();
});
afterEach(() => vi.useRealTimers());

describe("the suggestions", () => {
  it("change one line about every seven seconds", () => {
    open("new-day");
    const before = lines();
    wait(6900);
    expect(lines()).toEqual(before);
    wait(200);
    expect(lines().filter((line, n) => line !== before[n])).toHaveLength(1);
  });

  it("stay as they are while someone writes", () => {
    const write = open("new-day");
    const before = lines();
    write("Book");
    wait(30_000);
    expect(lines()).toEqual(before);
  });

  it("start with what is going on", () => {
    open("new-soon");
    fireEvent.click(screen.getByTestId("suggestion-0"));
    expect(onSuggestion).toHaveBeenCalledWith("Prep me for Design review");
  });
});

describe("the first steps", () => {
  it("are closed until tapped, and close again when one is taken", () => {
    open("new-gmail");
    const toggle = screen.getByTestId("first-steps-toggle");
    expect(toggle.textContent).toContain("1 of 4");
    expect(screen.queryByTestId("first-step-connect_calendar")).toBeNull();
    fireEvent.click(toggle);
    fireEvent.click(screen.getByTestId("first-step-connect_calendar"));
    expect(onStep).toHaveBeenCalledWith("connect_calendar");
  });

  it("are gone when they are all done, or not known", () => {
    expect(openSteps([{ key: "set_up_gaia", done: true }])).toBeNull();
    open("new-day");
    expect(screen.queryByTestId("first-steps")).toBeNull();
  });
});

describe("GAIA while someone writes", () => {
  it("perks up, then follows the words, then looks up when they pause", () => {
    const write = open("new-day");
    write("Bo");
    expect(seen.mood).toBe("excited");
    wait(530);
    expect(seen).toEqual({ mood: undefined, looksDown: true });
    wait(1000);
    expect(seen).toEqual({ mood: "hopeful", looksDown: false });
    write("Book");
    expect(seen.looksDown).toBe(true);
  });

  it("is startled awake at night", () => {
    open("new-night")("Hi");
    expect(seen.mood).toBe("surprised");
  });
});
