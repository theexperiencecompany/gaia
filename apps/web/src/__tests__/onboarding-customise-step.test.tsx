// @vitest-environment jsdom
/** The onboarding step where somebody makes GAIA their own: what each way out of it saves. */

import type { Mascot } from "@shared/api/generated";
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const save = vi.fn();
const account: { mascot: Mascot | null } = { mascot: null };
const patchCurrentUser = vi.fn();
const isBroken = { now: false };

vi.mock("@/features/mascot/api/mascotApi", () => ({
  mascotApi: { save: (mascot: Mascot) => save(mascot) },
}));
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => account,
  patchCurrentUser: (_client: unknown, patch: unknown) =>
    patchCurrentUser(patch),
}));
// WebGL and wasm: neither runs in jsdom.
vi.mock("@/features/mascot/components/MascotCanvas", () => ({
  MascotCanvas: () => {
    if (isBroken.now) throw new Error("GAIA fell over");
    return null;
  },
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/hooks/ui/useMobile", () => ({ useIsMobile: () => false }));
// A wide screen, and nobody asking for less motion.
vi.mock("@/hooks/ui/useMediaQuery", () => ({
  default: (query: string) => !query.includes("reduced-motion"),
}));

import { Customise } from "@/features/onboarding/components/stages/Customise";

/** A hundred tiles take a busy machine a while. */
const SLOW_MACHINE_MS = 10_000;

const dispatch = vi.fn();

/** jsdom lays nothing out; here everything is on screen. */
class EverythingIsVisible {
  constructor(
    private readonly report: (
      entries: Partial<IntersectionObserverEntry>[],
    ) => void,
  ) {}
  observe(target: Element) {
    this.report([{ target, isIntersecting: true }]);
  }
  unobserve() {
    // nothing is kept to let go of
  }
  disconnect() {
    // nothing is kept to let go of
  }
}

async function openStep() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Customise dispatch={dispatch} />
    </QueryClientProvider>,
  );
  // The tiles come a frame after GAIA and the rest.
  for (const tile of ["Sunshine", "Rubber duck"])
    await screen.findByLabelText(tile, {}, { timeout: SLOW_MACHINE_MS });
}

const press = (name: string) =>
  fireEvent.click(screen.getByRole("button", { name }));
const isOn = (name: string) =>
  screen.getByRole("button", { name }).getAttribute("aria-pressed") === "true";
const nameField = () => screen.getByPlaceholderText("Give it a name");

// The step fetches it only when shown; the first time takes seconds on a busy machine.
beforeAll(async () => {
  await import("@/features/mascot/components/MascotCustomiser");
}, 60_000);

beforeEach(() => {
  vi.clearAllMocks();
  vi.stubGlobal("IntersectionObserver", EverythingIsVisible);
  account.mascot = null;
  isBroken.now = false;
  save.mockImplementation(async (mascot: Mascot) => mascot);
});

describe("making GAIA their own in onboarding", () => {
  it("saves the name and the look to their account", async () => {
    await openStep();
    press("Sunshine");
    press("Rubber duck");
    fireEvent.change(nameField(), { target: { value: "  Momo " } });
    press("Save");

    const saved = {
      ...DEFAULT_MASCOT,
      name: "Momo",
      skin: "sunshine",
      gag: "rubber-duck",
    };
    await waitFor(() =>
      expect(patchCurrentUser).toHaveBeenCalledExactlyOnceWith({
        mascot: saved,
      }),
    );
    expect(save).toHaveBeenCalledExactlyOnceWith(saved);
  });

  it("keeps the look on screen when it could not be saved, and saves it on another try", async () => {
    save.mockRejectedValueOnce(new Error("offline"));
    await openStep();
    press("Sunshine");
    press("Save");

    await waitFor(() => expect(save).toHaveBeenCalledOnce());
    await waitFor(() =>
      expect(
        screen.getByRole("button", { name: "Save" }).hasAttribute("disabled"),
      ).toBe(false),
    );
    expect(dispatch).not.toHaveBeenCalled();
    expect(patchCurrentUser).not.toHaveBeenCalled();
    expect(isOn("Sunshine")).toBe(true);

    press("Save");
    await waitFor(() => expect(patchCurrentUser).toHaveBeenCalledOnce());
  });

  it("saves nothing when they skip it", async () => {
    await openStep();
    press("Sunshine");
    press("Skip for now");

    expect(dispatch).toHaveBeenCalledExactlyOnceWith({ type: "mascotChosen" });
    expect(save).not.toHaveBeenCalled();
  });

  it("still lets them past when the customiser breaks", async () => {
    isBroken.now = true;
    render(
      <QueryClientProvider client={new QueryClient()}>
        <Customise dispatch={dispatch} />
      </QueryClientProvider>,
    );
    await screen.findByText(/didn't load/);
    press("Skip for now");

    expect(dispatch).toHaveBeenCalledExactlyOnceWith({ type: "mascotChosen" });
  });

  it("starts from the GAIA they already have", async () => {
    account.mascot = { ...DEFAULT_MASCOT, name: "Pip", skin: "mint" };
    await openStep();

    expect(isOn("Mint")).toBe(true);
    expect(nameField()).toHaveProperty("value", "Pip");
  });

  it("cannot be saved without a name", async () => {
    await openStep();
    fireEvent.change(nameField(), { target: { value: "   " } });

    expect(
      screen.getByRole("button", { name: "Save" }).hasAttribute("disabled"),
    ).toBe(true);
  });

  it("lists the silly things first, and a second press takes one off", async () => {
    await openStep();
    const tabs = within(
      screen.getByRole("tablist", { name: "Accessories" }),
    ).getAllByRole("tab");

    expect(tabs[0].textContent).toBe("Silly");
    press("Rubber duck");
    expect(isOn("Rubber duck")).toBe(true);
    press("Rubber duck");
    expect(isOn("Rubber duck")).toBe(false);
  });

  it("surprises them with another look and keeps the name", async () => {
    await openStep();
    fireEvent.change(nameField(), { target: { value: "Momo" } });
    press("Surprise me");

    expect(isOn("GAIA")).toBe(false);
    expect(nameField()).toHaveProperty("value", "Momo");
  });
});
