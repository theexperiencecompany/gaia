// @vitest-environment jsdom
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { TruncatedText } from "./TruncatedText";

const CHAR_PX = 10;
const LINE_PX = 20;
let boxWidth = 100;
const resizeCallbacks = new Set<() => void>();

/** jsdom has no layout: a truncate box is one line of boxWidth, a line-clamp-2 box two lines of it. */
function textWidth(element: Element) {
  return (element.textContent?.length ?? 0) * CHAR_PX;
}

function clampLines(element: Element) {
  return element.classList.contains("line-clamp-2") ? 2 : null;
}

class FakeResizeObserver {
  private readonly callback: () => void;
  constructor(callback: () => void) {
    this.callback = callback;
  }
  observe() {
    resizeCallbacks.add(this.callback);
  }
  unobserve() {
    resizeCallbacks.delete(this.callback);
  }
  disconnect() {
    resizeCallbacks.delete(this.callback);
  }
}

function resizeBoxTo(width: number) {
  boxWidth = width;
  act(() => {
    for (const callback of resizeCallbacks) callback();
  });
}

async function focusText(text: string) {
  const trigger = screen.getByRole("button", { name: text });
  act(() => trigger.focus());
  return screen.findByRole("tooltip");
}

describe("TruncatedText", () => {
  beforeEach(() => {
    boxWidth = 100;
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);
    vi.spyOn(Element.prototype, "clientWidth", "get").mockImplementation(
      () => boxWidth,
    );
    vi.spyOn(Element.prototype, "scrollWidth", "get").mockImplementation(
      function (this: Element) {
        return clampLines(this)
          ? boxWidth
          : Math.max(boxWidth, textWidth(this));
      },
    );
    vi.spyOn(Element.prototype, "clientHeight", "get").mockImplementation(
      function (this: Element) {
        return (clampLines(this) ?? 1) * LINE_PX;
      },
    );
    vi.spyOn(Element.prototype, "scrollHeight", "get").mockImplementation(
      function (this: Element) {
        const lines = clampLines(this);
        if (!lines) return LINE_PX;
        const wrapped = Math.ceil(textWidth(this) / boxWidth);
        return Math.max(lines, wrapped) * LINE_PX;
      },
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    resizeCallbacks.clear();
  });

  it("shows the whole text in a tooltip when it overflows its line", async () => {
    const text = "Deploy and manage your Fly.io apps";
    render(<TruncatedText>{text}</TruncatedText>);

    expect((await focusText(text)).textContent).toBe(text);
  });

  it("stays plain text, with nothing to focus, when it fits", () => {
    render(<TruncatedText>Fly.io</TruncatedText>);

    expect(screen.getByText("Fly.io")).toBeDefined();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("gains its tooltip once a narrower box starts cutting it", async () => {
    boxWidth = 400;
    render(<TruncatedText>Connected as octocat</TruncatedText>);
    expect(screen.queryByRole("button")).toBeNull();

    resizeBoxTo(150);

    expect((await focusText("Connected as octocat")).textContent).toBe(
      "Connected as octocat",
    );
  });

  it("drops its tooltip once a wider box fits it again", () => {
    render(<TruncatedText>Connected as octocat</TruncatedText>);
    expect(screen.getByRole("button")).toBeDefined();

    resizeBoxTo(400);

    expect(screen.queryByRole("button")).toBeNull();
  });

  it("clamps to two lines and shows the rest in a tooltip", async () => {
    const text = "Read visitors, pageviews and goals";
    render(<TruncatedText lines={2}>{text}</TruncatedText>);

    expect((await focusText(text)).textContent).toBe(text);
  });

  it("keeps two lines that fit as plain text", () => {
    render(<TruncatedText lines={2}>Send SMS</TruncatedText>);

    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows the whole text a shortened label stands for, even when the label fits", async () => {
    boxWidth = 400;
    render(
      <TruncatedText fullText="Only sent to api.fly.io, api.machines.dev">
        api.fly.io and 1 more
      </TruncatedText>,
    );

    expect((await focusText("api.fly.io and 1 more")).textContent).toBe(
      "Only sent to api.fly.io, api.machines.dev",
    );
  });

  it("inside a row that is a button, adds no focus stop and still shows the whole text on hover", async () => {
    const text = "Deploy and manage your Fly.io apps";
    render(
      <button type="button">
        <TruncatedText>{text}</TruncatedText>
      </button>,
    );

    const row = screen.getByRole("button");
    expect(row.querySelector("[tabindex], [role]")).toBeNull();

    fireEvent.pointerMove(document.body, { pointerType: "mouse" });
    fireEvent.pointerEnter(
      screen.getByText(text).parentElement as HTMLElement,
      {
        pointerType: "mouse",
      },
    );
    expect((await screen.findByRole("tooltip")).textContent).toBe(text);
  });
});
