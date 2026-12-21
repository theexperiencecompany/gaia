// @vitest-environment jsdom
//
// A chat link into this app (the API links to `/integrations` with its
// FRONTEND_URL, so the absolute form is what arrives) stays in this tab;
// every other link opens beside the app.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeAll, describe, expect, it, vi } from "vitest";

import CustomAnchor from "@/features/chat/components/code-block/CustomAnchor";

// useCurrentUser fires GET /user/me on mount; with no API in the test, its network error is
// logged after the file finishes and tears the worker down mid-log (EnvironmentTeardownError).
vi.mock("@/features/auth/hooks/useCurrentUser", () => ({
  useCurrentUser: () => null,
}));

const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={new QueryClient()}>
    {children}
  </QueryClientProvider>
);

const renderedTarget = (href: string) => {
  const { getByRole, unmount } = render(
    <CustomAnchor href={href}>link</CustomAnchor>,
    { wrapper },
  );
  const target = getByRole("link").getAttribute("target");
  unmount();
  return target;
};

describe("CustomAnchor target", () => {
  beforeAll(() => {
    // jsdom has no IntersectionObserver; the anchor only uses it to defer
    // the metadata fetch, which is not under test here.
    vi.stubGlobal(
      "IntersectionObserver",
      class {
        observe() {
          // Never reports intersection: the anchor stays out of view.
        }
        unobserve() {
          // Nothing was observed.
        }
        disconnect() {
          // Nothing was observed.
        }
      },
    );
  });

  it("keeps an app link in this tab", () => {
    expect(renderedTarget(`${window.location.origin}/integrations`)).toBeNull();
    expect(renderedTarget("/integrations")).toBeNull();
  });

  it("opens any other origin beside the app", () => {
    expect(renderedTarget("https://docs.heygaia.io/setup")).toBe("_blank");
  });
});

// jsdom lays nothing out, so these pin the classes the browser check measured:
// a 400-char OAuth link rendered 2443px wide in a 736px bubble before them.
describe("CustomAnchor width", () => {
  const LONG_URL = `https://api.resend.com/oauth/authorize?${"client_id%3D".repeat(30)}`;
  const capped = (el: Element | null) =>
    el?.className.split(" ").includes("max-w-full");

  // A flex item is blockified, so an element around the label puts line breaks around the
  // link when the reply is read (the screen-over-time e2e, copy-paste).
  const labelIsBareText = (link: Element, label: string) =>
    link.childNodes.length === 1 &&
    link.firstChild?.nodeType === Node.TEXT_NODE &&
    link.textContent === label;

  it("ends a bare URL in an ellipsis inside a link no wider than its line", () => {
    const { getByRole } = render(
      <CustomAnchor href={LONG_URL}>{LONG_URL}</CustomAnchor>,
      { wrapper },
    );
    const link = getByRole("link");

    expect(link.className).toContain("truncate");
    expect(link.className).toContain("inline-block");
    expect(capped(link)).toBe(true);
    expect(capped(link.parentElement)).toBe(true);
    expect(labelIsBareText(link, LONG_URL)).toBe(true);
  });

  it("lets a worded label wrap instead of cutting it off", () => {
    const { getByRole } = render(
      <CustomAnchor href={LONG_URL}>sign in to Dodo</CustomAnchor>,
      { wrapper },
    );
    const link = getByRole("link");

    expect(link.className).not.toContain("truncate");
    expect(link.className).toContain("wrap-anywhere");
    expect(labelIsBareText(link, "sign in to Dodo")).toBe(true);
  });

  it("wraps a label without spaces that is not a URL, such as Japanese text", () => {
    const label = "ドードーにサインインする";
    const { getByRole } = render(
      <CustomAnchor href={LONG_URL}>{label}</CustomAnchor>,
      { wrapper },
    );
    const link = getByRole("link");

    expect(link.className).not.toContain("truncate");
    expect(link.className).toContain("wrap-anywhere");
    expect(labelIsBareText(link, label)).toBe(true);
  });
});
