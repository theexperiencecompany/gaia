// @vitest-environment jsdom
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { FeelingMascot } from "./FeelingMascot";

let putOnFace: (mood: string) => void = () => undefined;
vi.mock("@/features/mascot/components/Mascot", () => ({
  Mascot: ({ onFeeling }: { onFeeling: (mood: string) => void }) => {
    putOnFace = onFeeling;
    return <p>GAIA</p>;
  },
}));

/** GAIA's left edge, in a page whose content starts at 0. */
const standAt = (left: number) =>
  vi
    .spyOn(HTMLElement.prototype, "getBoundingClientRect")
    .mockReturnValue(new DOMRect(left, 0, 40, 40));

// It measures letters, which jsdom cannot.
vi.mock("torph/react", () => ({
  TextMorph: ({ children }: { children: string }) => <span>{children}</span>,
}));

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

const mouse = { pointerType: "mouse" };
const pass = (ms: number) => act(() => vi.advanceTimersByTime(ms));

it("shares the face it has on once the pointer rests on it, and keeps up with it", () => {
  standAt(200);
  render(<FeelingMascot look={DEFAULT_MASCOT} size={40} isAlive />);
  const gaia = screen.getByText("GAIA");
  act(() => putOnFace("excited"));

  fireEvent.pointerEnter(gaia, mouse);
  pass(200);
  fireEvent.pointerLeave(gaia, mouse);
  pass(2000);
  expect(screen.queryByText("Excited")).toBeNull();

  fireEvent.pointerEnter(gaia, mouse);
  pass(600);
  expect(screen.getByText("Excited")).toBeDefined();

  act(() => putOnFace("sad"));
  expect(screen.getByText("Sad")).toBeDefined();
});

it("keeps its thoughts to itself where they would run into the sidebar", () => {
  standAt(16);
  render(<FeelingMascot look={DEFAULT_MASCOT} size={40} isAlive />);
  act(() => putOnFace("excited"));

  fireEvent.pointerEnter(screen.getByText("GAIA"), mouse);
  pass(2000);
  expect(screen.queryByText("Excited")).toBeNull();
});
