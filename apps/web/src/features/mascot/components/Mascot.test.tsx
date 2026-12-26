// @vitest-environment jsdom
import { DEFAULT_MASCOT } from "@shared/mascot/options";
import { act, render, screen } from "@testing-library/react";
import { Suspense } from "react";
import { hydrateRoot } from "react-dom/client";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { Mascot } from "./Mascot";

vi.mock("@/features/mascot/components/MascotCanvas", () => ({
  MascotCanvas: () => <canvas />,
}));

function preferCalm(isCalm: boolean) {
  vi.stubGlobal("matchMedia", (media: string) => ({
    media,
    matches: isCalm,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

const first = <Mascot look={DEFAULT_MASCOT} size={100} isAlive isFirst />;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("Mascot", () => {
  it("is a picture in the page's HTML, fetched ahead when it is on screen first", () => {
    const html = renderToString(first);

    expect(html).toMatch(/<img[^>]+fetchPriority="high"/i);
  });

  it("waits for the screen unless it is on it first", () => {
    preferCalm(false);
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        observe = () => undefined;
        disconnect = () => undefined;
      },
    );
    const { container } = render(
      <Mascot look={DEFAULT_MASCOT} size={100} isAlive />,
    );

    expect(container.querySelector("canvas")).toBeNull();
    expect(container.querySelector("img")).not.toBeNull();
  });

  it("keeps still for a reader who asked for less motion, and the page takes over its HTML without complaint", async () => {
    const complaints = vi.spyOn(console, "error");
    const root = document.createElement("div");
    root.innerHTML = renderToString(first);
    preferCalm(true);
    await act(async () => {
      hydrateRoot(root, first);
    });

    expect(root.querySelector("canvas")).toBeNull();
    expect(root.querySelector("img")).not.toBeNull();
    expect(complaints).not.toHaveBeenCalled();
  });

  it("never makes the page around it wait while its living self loads", async () => {
    vi.resetModules();
    // The app's own next/dynamic, which suspends; vitest resolves the pages router's, which does not.
    vi.doMock("next/dynamic", async () => ({
      default: (await import("next/dist/shared/lib/app-dynamic")).default,
    }));
    vi.doMock(
      "@/features/mascot/components/MascotCanvas",
      () => new Promise(() => undefined),
    );
    preferCalm(false);
    const { Mascot: Loading } = await import("./Mascot");
    render(
      <Suspense fallback={<p>the page is gone</p>}>
        <p>the page</p>
        <Loading look={DEFAULT_MASCOT} size={100} isAlive isFirst />
      </Suspense>,
    );
    await act(async () => undefined);

    expect(screen.queryByText("the page is gone")).toBeNull();
    expect(screen.getByText("the page")).toBeDefined();
  });
});
