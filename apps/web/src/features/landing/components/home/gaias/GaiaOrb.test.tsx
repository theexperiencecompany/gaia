// @vitest-environment jsdom
import { act, fireEvent, screen } from "@testing-library/react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { beforeEach, expect, it, vi } from "vitest";
import { DealSkins } from "./DealSkins";
import { GaiaOrb } from "./GaiaOrb";

vi.mock("@/features/mascot/components/MascotCanvas", () => ({
  MascotCanvas: () => null,
}));

const page = (
  <>
    <DealSkins />
    <GaiaOrb turn={0} size={80} />
    <GaiaOrb turn={1} size={80} />
  </>
);

const pictures = (root: ParentNode) =>
  [...root.querySelectorAll("img")].map((image) => image.getAttribute("src"));

/** The page's HTML after a browser has read it, its scripts run in place. */
function load(): HTMLElement {
  window.gaiaSkins = undefined;
  const root = document.createElement("div");
  root.innerHTML = renderToString(page);
  document.body.replaceChildren(root);
  for (const script of root.querySelectorAll("script")) {
    vi.spyOn(document, "currentScript", "get").mockReturnValue(script);
    new Function(script.textContent)();
  }
  return root;
}

beforeEach(() => {
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
});

it("shows different small GAIAs from load to load, before React has run", () => {
  const loads = new Set(
    Array.from({ length: 12 }, () => pictures(load()).join()),
  );

  expect(loads.size).toBeGreaterThan(1);
});

it("keeps the ones it dealt when React takes over, and gives a clicked one another look", async () => {
  const complaints = vi.spyOn(console, "error");
  const root = load();
  const dealt = pictures(root);

  await act(async () => {
    hydrateRoot(root, page);
  });
  expect(pictures(root)).toEqual(dealt);
  expect(complaints).not.toHaveBeenCalled();

  const [first] = screen.getAllByRole("button");
  fireEvent.click(first);
  expect(pictures(root)[0]).not.toBe(dealt[0]);
  expect(pictures(root)[1]).toBe(dealt[1]);
});
