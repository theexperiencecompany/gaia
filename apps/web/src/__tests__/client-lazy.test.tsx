// @vitest-environment jsdom
import { render, screen, waitFor } from "@testing-library/react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { clientLazy } from "@/lib/clientLazy";

describe("clientLazy", () => {
  it("renders fallback on the server without invoking the module loader", () => {
    const loader = vi.fn(async () => ({
      default: () => <span>loaded</span>,
    }));
    const LazyWidget = clientLazy(
      loader,
      <span data-testid="fallback">loading</span>,
    );

    const html = renderToStaticMarkup(<LazyWidget />);
    expect(html).toContain("loading");
    expect(html).not.toContain("loaded");
    expect(loader).not.toHaveBeenCalled();
  });

  it("loads and renders the component with forwarded props on the client", async () => {
    const loader = vi.fn(async () => ({
      default: ({ label }: { label: string }) => (
        <span data-testid="resolved">{label}</span>
      ),
    }));
    const LazyWidget = clientLazy(loader, <span>loading</span>);

    render(<LazyWidget label="ready" />);

    await waitFor(() =>
      expect(screen.getByTestId("resolved").textContent).toBe("ready"),
    );
    expect(loader).toHaveBeenCalledTimes(1);
  });
});
