// @vitest-environment jsdom
/** A picture or library that fails to load is reported, and never left as an unhandled rejection. */
import { act, render, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FooterWordmark } from "@/components/navigation/FooterWordmark";
import FlowchartPreview from "@/features/chat/components/code-block/FlowchartPreview";

const recovery = vi.hoisted(() => ({ recoverFromChunkError: vi.fn() }));
vi.mock("@/lib/chunkErrorRecovery", () => recovery);

const mermaid = vi.hoisted(() => ({
  broken: true,
  contentLoaded: vi.fn(),
}));
vi.mock("mermaid", () => ({
  default: {
    initialize: () => {
      if (mermaid.broken) throw new Error("Failed to load chunk");
    },
    contentLoaded: mermaid.contentLoaded,
  },
}));

const logged = vi.spyOn(console, "error").mockImplementation(() => undefined);

beforeEach(() => {
  logged.mockClear();
  recovery.recoverFromChunkError.mockReset().mockReturnValue("ignored");
});
afterEach(() => vi.unstubAllGlobals());

describe("a diagram whose library fails to load", () => {
  it("offers the failure to the reload recovery, and loads on the next preview", async () => {
    mermaid.broken = true;
    recovery.recoverFromChunkError.mockReturnValue("reloading");
    const first = render(<FlowchartPreview>graph TD</FlowchartPreview>);
    await waitFor(() =>
      expect(recovery.recoverFromChunkError).toHaveBeenCalledWith(
        expect.objectContaining({ message: "Failed to load chunk" }),
      ),
    );
    expect(logged).not.toHaveBeenCalled();
    first.unmount();

    mermaid.broken = false;
    render(<FlowchartPreview>graph TD</FlowchartPreview>);
    await waitFor(() => expect(mermaid.contentLoaded).toHaveBeenCalled());
  });
});

describe("the footer wordmark when its logo fails to load", () => {
  it("logs the failure on the first draw and again after a resize", async () => {
    vi.stubGlobal(
      "Image",
      class {
        onerror: (event: Event) => void = () => undefined;
        set src(_: string) {
          queueMicrotask(() => this.onerror(new Event("error")));
        }
      },
    );
    Object.defineProperty(document, "fonts", {
      configurable: true,
      value: { load: () => Promise.resolve([]) },
    });

    render(<FooterWordmark />);
    await waitFor(() => expect(logged).toHaveBeenCalledTimes(1));

    act(() => {
      window.dispatchEvent(new Event("resize"));
    });
    await waitFor(() => expect(logged).toHaveBeenCalledTimes(2));
    expect(logged.mock.calls[0][0]).toBe("Failed to draw the footer wordmark:");
  });
});
