// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { LiveScreen } from "@/features/chat/components/bubbles/bot/LiveScreen";
import { LiveTools } from "@/features/chat/components/bubbles/bot/LiveTools";
import type {
  BrowserNativeControl,
  BrowserPageQuestion,
} from "@/types/features/browserTaskTypes";
import { useLiveBrowser } from "./useLiveBrowser";

const device = vi.hoisted(() => ({ touch: false }));
vi.mock("@/hooks/ui/useMediaQuery", () => ({ default: () => device.touch }));

class Socket {
  static readonly OPEN = 1;
  static last: Socket;
  readyState = 1;
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  constructor() {
    Socket.last = this;
  }
  readonly sent: Record<string, unknown>[] = [];
  readonly send = (raw: string) => this.sent.push(JSON.parse(raw));
  readonly close = vi.fn();
}

function Page() {
  const live = useLiveBrowser("wss://api/live/s1", true);
  return (
    <>
      <LiveScreen live={live} interactive />
      <LiveTools live={live} />
    </>
  );
}

function hostSays(message: object) {
  act(() => Socket.last.onmessage?.({ data: JSON.stringify(message) }));
}

function said(type: string) {
  return Socket.last.sent.filter((message) => message.type === type);
}

const COUNTRY: BrowserNativeControl = {
  id: 7,
  kind: "select",
  x: 640,
  y: 80,
  width: 320,
  height: 40,
  label: "Country",
  value: "",
  selected: 0,
  min: "",
  max: "",
  step: "",
  options: [
    { label: "India", group: "", disabled: false, hidden: false },
    { label: "France", group: "Europe", disabled: false, hidden: false },
  ],
};

const SURE: BrowserPageQuestion = {
  number: 1,
  kind: "confirm",
  message: "Delete it?",
  answer: "",
  site: "shop.test",
};

beforeEach(() => {
  device.touch = false;
  vi.stubGlobal("WebSocket", Socket);
  render(<Page />);
  act(() => Socket.last.onopen?.());
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("a page's own dropdowns and dates", () => {
  it("lays the device's own list over the dropdown and sends what is picked", () => {
    hostSays({ type: "controls", controls: [COUNTRY] });

    const list = screen.getByLabelText("Country");
    expect(list.style.left).toBe("50%");
    expect(list.style.width).toBe("25%");
    fireEvent.change(list, { target: { value: "1" } });

    expect(said("pick")).toEqual([{ type: "pick", id: 7, choice: 1 }]);
  });

  it("leaves a tap on it to the phone, and still scrolls a drag that starts there", () => {
    hostSays({ type: "controls", controls: [COUNTRY] });
    const list = screen.getByLabelText("Country");
    const at = { clientX: 10, clientY: 90 };

    fireEvent.touchStart(list, { touches: [at] });
    expect(fireEvent.touchEnd(list, { touches: [] })).toBe(true);
    expect(said("mouse")).toEqual([]);

    fireEvent.touchStart(list, { touches: [at] });
    fireEvent.touchMove(list, { touches: [{ clientX: 10, clientY: 40 }] });
    expect(fireEvent.touchEnd(list, { touches: [] })).toBe(false);
  });

  it("does not overwrite a date while the user is still typing it", () => {
    const day = {
      ...COUNTRY,
      kind: "date" as const,
      label: "Day",
      options: [],
    };
    hostSays({ type: "controls", controls: [{ ...day, value: "2026-01-01" }] });
    const input = screen.getByLabelText<HTMLInputElement>("Day");

    input.focus();
    fireEvent.change(input, { target: { value: "2026-12-25" } });
    hostSays({ type: "controls", controls: [{ ...day, value: "2026-12-02" }] });
    expect(input.value).toBe("2026-12-25");

    input.blur();
    hostSays({ type: "controls", controls: [{ ...day, value: "2027-02-03" }] });
    expect(input.value).toBe("2027-02-03");
  });
});

describe("a page that asks", () => {
  it("shows its question and sends the answer once", async () => {
    hostSays({ type: "question", question: SURE });

    expect(await screen.findByText("shop.test says")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "OK" }));

    expect(said("answer")).toEqual([
      { type: "answer", number: 1, accept: true },
    ]);
    expect(screen.queryByText("Delete it?")).toBeNull();
  });

  it("asks again when the page asks the very same thing twice", async () => {
    hostSays({ type: "question", question: SURE });
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));

    hostSays({ type: "question", question: { ...SURE, number: 2 } });
    fireEvent.click(await screen.findByRole("button", { name: "OK" }));

    expect(said("answer")).toEqual([
      { type: "answer", number: 1, accept: false },
      { type: "answer", number: 2, accept: true },
    ]);
  });

  it("sends what is typed into a prompt, which starts with the page's own text", async () => {
    const question = {
      ...SURE,
      kind: "prompt",
      message: "Name?",
      answer: "Sam",
    };
    hostSays({ type: "question", question });
    const field = await screen.findByLabelText<HTMLInputElement>("Name?");
    expect(field.value).toBe("Sam");

    fireEvent.change(field, { target: { value: "Sammy" } });
    fireEvent.keyDown(field, { key: "Enter" });

    expect(said("answer")).toEqual([
      { type: "answer", number: 1, accept: true, text: "Sammy" },
    ]);
  });

  it.each([
    ["a laptop", false],
    ["a phone, whose keyboard would hide it as it opens", true],
  ])(
    "puts the cursor in a prompt's field on %s only when that helps",
    async (_, touch) => {
      device.touch = touch;
      hostSays({ type: "question", question: { ...SURE, kind: "prompt" } });

      const field = await screen.findByLabelText("Delete it?");

      expect(document.activeElement === field).toBe(!touch);
    },
  );
});

const surface = () =>
  document.querySelector("[contenteditable=true]") as HTMLElement;

describe("typing on the page", () => {
  it("is a place that takes typing, so an extension's single-key shortcuts leave it alone", () => {
    fireEvent.mouseDown(document.querySelector("canvas") as HTMLCanvasElement);
    expect(document.activeElement).toBe(surface());
    expect(surface().getAttribute("inputmode")).toBe("none");

    fireEvent.keyDown(surface(), { key: "r", code: "KeyR", keyCode: 82 });

    expect(said("key")).toMatchObject([
      { event: "keyDown", key: "r", text: "r", modifiers: 0 },
    ]);
  });

  it("sends a word an input method composed once, whole, and keeps none of it", () => {
    fireEvent.keyDown(surface(), { key: "Process", keyCode: 229 });
    fireEvent.compositionStart(surface());
    surface().append("にほん");
    fireEvent.keyDown(surface(), {
      key: "Enter",
      keyCode: 13,
      isComposing: true,
    });
    fireEvent.compositionEnd(surface(), { data: "日本" });
    fireEvent.keyUp(surface(), { key: "Process", keyCode: 229 });

    expect(said("key")).toEqual([]);
    expect(said("text")).toEqual([{ type: "text", text: "日本" }]);
    expect(surface().childNodes).toHaveLength(0);
  });

  it("sends nothing for a word given up on", () => {
    fireEvent.compositionStart(surface());
    fireEvent.compositionEnd(surface(), { data: "" });

    expect(said("text")).toEqual([]);
  });

  it("never lets the user's own browser write into the picture", () => {
    expect(
      fireEvent(surface(), new InputEvent("beforeinput", { cancelable: true })),
    ).toBe(false);
  });
});

describe("a page whose own field is already focused", () => {
  /** Show the first picture, as a browser that decodes images would. */
  const showPicture = () => {
    const pictures: { onload: (() => void) | null }[] = [];
    vi.stubGlobal(
      "Image",
      class {
        onload: (() => void) | null = null;
        naturalWidth = 1280;
        naturalHeight = 800;
        src = "";
        constructor() {
          pictures.push(this);
        }
      },
    );
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      drawImage: vi.fn(),
    } as unknown as CanvasRenderingContext2D);
    cleanup();
    render(<Page />);
    act(() => Socket.last.onopen?.());
    act(() => pictures.at(-1)?.onload?.());
  };

  it("takes typing as soon as it is shown, before any click", () => {
    showPicture();

    expect(document.activeElement).toBe(surface());
  });

  it("leaves the user where they are when they are already typing elsewhere", () => {
    const composer = document.body.appendChild(document.createElement("input"));
    composer.focus();

    showPicture();

    expect(document.activeElement).toBe(composer);
    composer.remove();
  });
});

describe("pasting", () => {
  it("sends what the user's own device pastes, never the key that asked for it", () => {
    fireEvent.keyDown(surface(), { key: "v", keyCode: 86, ctrlKey: true });
    fireEvent.paste(surface(), { clipboardData: { getData: () => "482913" } });

    expect(said("key")).toEqual([]);
    expect(said("text")).toEqual([
      { type: "text", text: "482913", paste: true },
    ]);
  });

  it("pastes from the phone's clipboard at a tap", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      platform: "iPhone",
      clipboard: { readText: async () => "482913" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Paste" }));
    await vi.waitFor(() => expect(said("text")).toHaveLength(1));

    expect(said("text")[0]).toMatchObject({ text: "482913", paste: true });
  });

  it("offers a box to paste into when the clipboard is refused", async () => {
    vi.stubGlobal("navigator", {
      ...navigator,
      platform: "iPhone",
      clipboard: { readText: () => Promise.reject(new Error("refused")) },
    });
    fireEvent.click(screen.getByRole("button", { name: "Paste" }));
    const box = await screen.findByLabelText("Text to paste into the page");

    fireEvent.paste(box, { clipboardData: { getData: () => "482913" } });

    expect(said("text")).toEqual([
      { type: "text", text: "482913", paste: true },
    ]);
    expect(screen.queryByText("Paste here")).toBeNull();
  });
});
