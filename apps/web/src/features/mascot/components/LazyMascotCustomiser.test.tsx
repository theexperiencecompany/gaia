// @vitest-environment jsdom
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useMascotDraft } from "@/features/mascot/hooks/useMascotDraft";

vi.mock("@/features/mascot/components/MascotCustomiser", () => ({
  MascotCustomiser: () => <p>The wardrobe</p>,
}));
vi.mock("@/features/mascot/components/MascotCanvas", () => ({}));
const startPlayer = vi.fn(async () => undefined);
vi.mock("@/features/mascot/lib/prepareLook", () => ({
  startPlayer: () => startPlayer(),
}));
const preloadFirstTiles = vi.fn();
vi.mock("@/features/mascot/lib/preloadFirstTiles", () => ({
  preloadFirstTiles: () => preloadFirstTiles(),
}));

const preferCalm = (isCalm: boolean) =>
  vi.stubGlobal("matchMedia", () => ({ matches: isCalm }));

/** A page on which nothing has been loaded yet. */
async function freshPage() {
  vi.resetModules();
  const { LazyMascotCustomiser } = await import("./LazyMascotCustomiser");
  const { preloadCustomiser } = await import(
    "@/features/mascot/lib/customiserCode"
  );
  const Opened = () => (
    <LazyMascotCustomiser edit={useMascotDraft(DEFAULT_MASCOT)} />
  );
  return { Opened, preloadCustomiser };
}

beforeEach(() => {
  vi.clearAllMocks();
  preferCalm(false);
});
afterEach(() => vi.unstubAllGlobals());

it("opens on what was loaded ahead, with no loading state in between", async () => {
  const { Opened, preloadCustomiser } = await freshPage();
  preloadCustomiser();
  await waitFor(() => expect(preloadFirstTiles).toHaveBeenCalled());
  await vi.dynamicImportSettled();

  render(<Opened />);
  expect(screen.getByText("The wardrobe")).toBeTruthy();
});

it("starts the player and the first tiles while its own code is still on its way", async () => {
  const { Opened } = await freshPage();
  render(<Opened />);
  expect(screen.getByLabelText("Getting GAIA ready")).toBeTruthy();

  await screen.findByText("The wardrobe");
  await waitFor(() => expect(startPlayer).toHaveBeenCalled());
  expect(preloadFirstTiles).toHaveBeenCalled();
});

it("loads no player for somebody who asks for less motion", async () => {
  preferCalm(true);
  const { Opened, preloadCustomiser } = await freshPage();
  preloadCustomiser();
  await waitFor(() => expect(preloadFirstTiles).toHaveBeenCalled());
  await vi.dynamicImportSettled();
  render(<Opened />);

  expect(screen.getByText("The wardrobe")).toBeTruthy();

  expect(startPlayer).not.toHaveBeenCalled();
});
