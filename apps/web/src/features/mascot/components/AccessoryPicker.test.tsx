// @vitest-environment jsdom
import { DEFAULT_MASCOT, type MascotLook } from "@shared/mascot/options";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { useMascotDraft } from "@/features/mascot/hooks/useMascotDraft";

const artFile = vi.fn<(path: string, priority?: string) => Promise<Blob>>();
vi.mock("@/hooks/ui/useMediaQuery", () => ({ default: () => false }));
vi.mock("@/features/mascot/lib/artFile", () => ({
  artFile: (path: string, priority?: string) => artFile(path, priority),
}));
const prepareLook = vi.fn<(look: MascotLook) => Promise<void>>();
vi.mock("@/features/mascot/lib/prepareLook", () => ({
  prepareLook: (look: MascotLook) => prepareLook(look),
}));

import { AccessoryPicker } from "./AccessoryPicker";

function Picker() {
  return <AccessoryPicker edit={useMascotDraft(DEFAULT_MASCOT)} />;
}

const downloads = () => artFile.mock.calls.map(([path]) => path);

// jsdom has no animations, and HeroUI asks a tab for its own as it opens.
Element.prototype.getAnimations = () => [];

beforeEach(() => {
  vi.clearAllMocks();
  artFile.mockResolvedValue(new Blob());
  prepareLook.mockResolvedValue();
});

it("downloads what the open tab holds, and another tab's only once it is opened", () => {
  render(<Picker />);
  expect(downloads()).toContain("gag/traffic-cone/top.webp");
  expect(downloads()).not.toContain("headwear/crown/top.webp");

  fireEvent.click(screen.getByRole("tab", { name: "Hats" }));
  expect(downloads()).toContain("headwear/crown/top.webp");
});

it("gets an accessory ready for what GAIA has on now as the pointer reaches it", async () => {
  render(<Picker />);
  fireEvent.click(screen.getByRole("button", { name: "Traffic cone" }));
  fireEvent.click(screen.getByRole("tab", { name: "Glasses" }));
  fireEvent.pointerEnter(screen.getByRole("button", { name: "Aviators" }));

  await waitFor(() =>
    expect(prepareLook).toHaveBeenLastCalledWith(
      expect.objectContaining({ gag: "traffic-cone", eyewear: "aviators" }),
    ),
  );
});

it("marks what is worn, and takes it off on a second press", () => {
  render(<Picker />);
  const cone = screen.getByRole("button", { name: "Traffic cone" });
  fireEvent.click(cone);
  expect(cone.getAttribute("aria-pressed")).toBe("true");
  fireEvent.click(cone);
  expect(cone.getAttribute("aria-pressed")).toBe("false");
});
