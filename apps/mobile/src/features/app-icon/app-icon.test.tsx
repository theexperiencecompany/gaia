import { DEFAULT_MASCOT } from "@gaia/shared/mascot/options";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { settings } from "../../../test/phone";
import { AppIconScreen } from "./AppIconScreen";
import { followGaia, useAppIconStore } from "./app-icon-store";

// The phone itself, which each test stands in for.
vi.mock("./icon-changer", () => ({ iconChanger: null }));

const SAMURAI = { ...DEFAULT_MASCOT, skin: "samurai" as const };
const ROSE = { ...DEFAULT_MASCOT, skin: "rose" as const };
let onPhone: string | null;
/** Every time the phone was asked, which is every time Apple's alert comes. */
let asked: (string | null)[];
let answer: () => Promise<void>;
const changer = {
  current: () => onPhone,
  change: async (icon: string | null) => {
    asked.push(icon);
    await answer();
    onPhone = icon;
  },
};

const tap = (testID: string) =>
  act(async () => {
    fireEvent.click(screen.getByTestId(testID));
  });
const isThere = (testID: string) => screen.queryByTestId(testID) !== null;
const shown = () => screen.getByTestId("app-icon-name").textContent;
const kept = () => useAppIconStore.getState();

beforeEach(() => {
  onPhone = null;
  asked = [];
  answer = async () => undefined;
  settings.clear();
  useAppIconStore.setState({ changer, icon: "gaia", isMatching: true });
});

describe("the icon's page", () => {
  it("only shows what they tap, and asks the phone once when they save", async () => {
    render(<AppIconScreen look={DEFAULT_MASCOT} />);
    expect(isThere("app-icon-save")).toBe(false);
    await tap("app-icon-halloween");
    await tap("app-icon-my-rose");
    expect(shown()).toBe("Rose");
    expect(asked).toEqual([]);
    await tap("app-icon-save");
    expect(asked).toEqual(["my-rose"]);
    expect(kept()).toMatchObject({ icon: "my-rose", isMatching: false });
    expect(isThere("app-icon-save")).toBe(false);
  });

  it("has nothing to save once they are back on the icon in use", async () => {
    useAppIconStore.setState({ isMatching: false });
    render(<AppIconScreen look={DEFAULT_MASCOT} />);
    await tap("app-icon-halloween");
    expect(isThere("app-icon-save")).toBe(true);
    await tap("app-icon-gaia");
    expect(isThere("app-icon-save")).toBe(false);
  });

  it("matches their GAIA only once that is saved", async () => {
    useAppIconStore.setState({ icon: "halloween", isMatching: false });
    render(<AppIconScreen look={SAMURAI} />);
    await tap("app-icon-match");
    expect(shown()).toBe("Samurai");
    expect(asked).toEqual([]);
    expect(kept().isMatching).toBe(false);
    await tap("app-icon-save");
    expect(asked).toEqual(["my-samurai"]);
    expect(kept()).toMatchObject({ icon: "my-samurai", isMatching: true });
  });

  it("keeps an icon that stops following without asking the phone", async () => {
    render(<AppIconScreen look={DEFAULT_MASCOT} />);
    await tap("app-icon-match");
    await tap("app-icon-save");
    expect(asked).toEqual([]);
    expect(kept()).toMatchObject({ icon: "gaia", isMatching: false });
  });

  it("changes nothing when they leave without saving", async () => {
    const { unmount } = render(<AppIconScreen look={DEFAULT_MASCOT} />);
    await tap("app-icon-halloween");
    unmount();
    expect(asked).toEqual([]);
    expect(kept()).toMatchObject({ icon: "gaia", isMatching: true });
    render(<AppIconScreen look={DEFAULT_MASCOT} />);
    expect(shown()).toBe("GAIA");
  });

  it("keeps their choice when the phone refuses, to try again", async () => {
    vi.spyOn(console, "warn").mockReturnValueOnce();
    answer = async () => {
      throw new Error("iOS said no");
    };
    render(<AppIconScreen look={DEFAULT_MASCOT} />);
    await tap("app-icon-halloween");
    await tap("app-icon-save");
    expect(shown()).toBe("Halloween");
    expect(kept()).toMatchObject({ icon: "gaia", isMatching: true });
    answer = async () => undefined;
    await tap("app-icon-save");
    expect(kept().icon).toBe("halloween");
  });

  it("asks once however often Save is tapped while the alert is up", async () => {
    let close: () => void = () => undefined;
    answer = () =>
      new Promise((resolve) => {
        close = resolve;
      });
    render(<AppIconScreen look={DEFAULT_MASCOT} />);
    await tap("app-icon-halloween");
    await tap("app-icon-save");
    await tap("app-icon-save");
    expect(asked).toEqual(["halloween"]);
    await act(async () => close());
    expect(isThere("app-icon-save")).toBe(false);
  });
});

describe("an icon that follows their GAIA", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("changes once, after the wardrobe has closed, to what they saved last", async () => {
    followGaia(SAMURAI);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(asked).toEqual([]);
    followGaia(ROSE);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(asked).toEqual(["my-rose"]);
  });

  it("stays as it is once they picked one themselves", async () => {
    useAppIconStore.setState({ icon: "halloween", isMatching: false });
    followGaia(ROSE);
    await vi.advanceTimersByTimeAsync(5_000);
    expect(asked).toEqual([]);
  });
});
