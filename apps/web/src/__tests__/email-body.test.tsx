// @vitest-environment jsdom
/** An email is someone else's page: it cannot ask for input, run code, load from other sites or open one unasked. */

import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { EmailBody } from "@/components/card-kit/EmailBody";
import { setThemePreference } from "@/lib/theme/theme";

const MAIL = `
  <p>Hello</p>
  <form action="https://evil.example"><input name="password"><button>Sign in</button></form>
  <script>alert(1)</script>
  <iframe src="https://evil.example/login"></iframe>
  <base href="https://evil.example/">
  <img src="https://evil.example/pixel.png">
  <a href="https://evil.example/offer">Offer</a>`;

function renderMail(html: string): HTMLIFrameElement {
  const { container } = render(<EmailBody html={html} isPaper />);
  const frame = container.querySelector("iframe");
  if (!frame) throw new Error("the email is not framed");
  return frame;
}

/** The framed page, parsed from what the frame was given. */
function framedPage(frame: HTMLIFrameElement): Document {
  return new DOMParser().parseFromString(
    frame.getAttribute("srcdoc") ?? "",
    "text/html",
  );
}

function policy(frame: HTMLIFrameElement): string {
  return (
    framedPage(frame)
      .querySelector('meta[http-equiv="Content-Security-Policy"]')
      ?.getAttribute("content") ?? ""
  );
}

/** jsdom does not load srcdoc, so put the page in the frame and say it loaded, as a browser does. */
function loadFrame(frame: HTMLIFrameElement): Document {
  const page = frame.contentDocument as Document;
  page.body.innerHTML = framedPage(frame).body.innerHTML;
  fireEvent.load(frame);
  return page;
}

afterEach(() => vi.restoreAllMocks());

describe("EmailBody", () => {
  it("frames the mail in a page that can run no script", () => {
    const frame = renderMail(MAIL);

    expect(frame.getAttribute("sandbox")).toBe("allow-same-origin");
    expect(policy(frame)).toMatch(/^default-src 'none'/);
    expect(framedPage(frame).body.textContent).toContain("Hello");
  });

  it("keeps no form, script, frame or base address", () => {
    const page = framedPage(renderMail(MAIL));

    expect(
      page.querySelectorAll("form, input, button, script, iframe, base[href]"),
    ).toHaveLength(0);
  });

  it("loads other sites' images only after the user asks", () => {
    const frame = renderMail(MAIL);
    expect(policy(frame)).toContain("img-src data:;");

    fireEvent.click(screen.getByRole("button", { name: /show images/i }));

    expect(policy(frame)).toMatch(/img-src [^;]*https:/);
    expect(screen.queryByRole("button", { name: /show images/i })).toBeNull();
  });

  it.each([
    ["an image", '<img src="https://shop.example/a.png">'],
    ["an image with no protocol", '<img src="//shop.example/a.png">'],
    ["a sized image", '<img srcset="a.png 1x, https://shop.example/a.png 2x">'],
    ["a table background", '<table background="http://shop.example/a.png">'],
    [
      "a CSS background",
      `<p style="background:url('https://shop.example/a.png')">Hi</p>`,
    ],
    [
      "a CSS image set",
      `<p style="background-image:image-set('https://shop.example/a.png' 1x)">Hi</p>`,
    ],
  ])("offers to show %s", (_kind, html) => {
    renderMail(html);

    expect(screen.getByRole("button", { name: /show images/i })).toBeTruthy();
  });

  it.each([
    ["no image", "<p>Hello</p>"],
    ["only its own image", '<img src="data:image/png;base64,iVBOR//w0KGgo=">'],
  ])("offers nothing on a mail with %s", (_kind, html) => {
    renderMail(html);

    expect(screen.queryByRole("button", { name: /show images/i })).toBeNull();
  });

  it("asks about a link that names a site but no protocol", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const frame = renderMail('<a href="//shop.example/order">Order</a>');
    const link = loadFrame(frame).querySelector("a") as HTMLAnchorElement;

    await act(async () => {
      fireEvent.click(link);
    });
    fireEvent.click(await screen.findByRole("button", { name: /open link/i }));

    await waitFor(() =>
      expect(open).toHaveBeenCalledWith(
        "https://shop.example/order",
        "_blank",
        "noopener,noreferrer",
      ),
    );
  });

  it("opens a link only after the user confirms its host", async () => {
    const open = vi.spyOn(window, "open").mockReturnValue(null);
    const frame = renderMail(MAIL);
    const link = loadFrame(frame).querySelector("a") as HTMLAnchorElement;

    await act(async () => {
      fireEvent.click(link);
    });
    expect(open).not.toHaveBeenCalled();
    expect((await screen.findByRole("dialog")).textContent).toContain(
      "evil.example",
    );

    fireEvent.click(screen.getByRole("button", { name: /open link/i }));
    await waitFor(() =>
      expect(open).toHaveBeenCalledWith(
        "https://evil.example/offer",
        "_blank",
        "noopener,noreferrer",
      ),
    );
  });

  it("stands a theme change while its page is still loading, and wears it once it is there", async () => {
    await act(async () => setThemePreference("dark"));
    const frame = renderMail(MAIL);
    const ready = frame.contentDocument as Document;
    // What a browser holds between two pages: a document with nothing in it yet.
    const between = document.implementation.createHTMLDocument();
    between.documentElement.remove();
    const shown = vi.spyOn(frame, "contentDocument", "get");
    shown.mockReturnValue(between);

    await act(async () => setThemePreference("light"));

    shown.mockReturnValue(ready);
    frame.style.color = "rgb(1, 2, 3)";
    fireEvent.load(frame);
    expect(ready.documentElement.style.color).toBe("rgb(1, 2, 3)");
  });
});
