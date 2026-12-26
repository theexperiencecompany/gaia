// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const moods: (string | undefined)[] = [];

// WebGL and wasm: neither runs in jsdom.
vi.mock("next/dynamic", () => ({
  default:
    () =>
    ({
      activity,
      pokeLabel,
      onPoke,
    }: {
      activity: { mood?: string };
      pokeLabel: string;
      onPoke: () => void;
    }) => {
      moods.push(activity.mood);
      return (
        <button type="button" onClick={onPoke}>
          {pokeLabel}
        </button>
      );
    },
}));

import { PageGaia } from "./PageGaia";

const picture = () => document.querySelector("img")?.getAttribute("src") ?? "";

beforeEach(() => {
  moods.length = 0;
  vi.useFakeTimers();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("stays a picture of the page's pose for people who ask for less motion", () => {
  render(<PageGaia pose="card" />);

  expect(picture()).toContain("card.webp");
  expect(screen.queryByRole("button")).toBeNull();
});

it("shows that picture until it is alive, and answers a click with a face that passes", () => {
  vi.stubGlobal("matchMedia", (media: string) =>
    Object.assign(new EventTarget(), { matches: false, media }),
  );
  render(<PageGaia pose="card" />);
  expect(picture()).toContain("card.webp");
  expect(moods.at(-1)).toBeUndefined();

  fireEvent.click(screen.getByRole("button", { name: "Say hi to GAIA" }));
  expect(moods.at(-1)).toBe("stars");

  act(() => vi.advanceTimersByTime(5000));
  expect(moods.at(-1)).toBeUndefined();
});
