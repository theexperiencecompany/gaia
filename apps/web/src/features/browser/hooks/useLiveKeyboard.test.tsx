// @vitest-environment jsdom
/**
 * A finger on the live page, end to end in the browser: what a tap opens and what
 * typing then sends. The hidden input appears only once the stream is live, so every
 * case mounts it late, the way that once dropped every keystroke typed on a phone.
 */
import { fireEvent, render } from "@testing-library/react";
import { useRef, useState } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type {
  BrowserLiveInputMessage,
  BrowserTypingField,
} from "@/types/features/browserTaskTypes";
import { useLiveInput } from "./useLiveInput";
import { useLiveKeyboard } from "./useLiveKeyboard";

const EMAIL: BrowserTypingField = {
  x: 20,
  y: 100,
  width: 300,
  height: 40,
  type: "email",
  inputmode: "",
  autocomplete: "username",
};
const PASSWORD: BrowserTypingField = {
  ...EMAIL,
  y: 200,
  type: "password",
  autocomplete: "",
};

const send = vi.fn<(msg: BrowserLiveInputMessage) => void>();

function Harness({ live }: { live: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [typing, setTyping] = useState<HTMLElement | null>(null);
  const cssSizeRef = useRef({ w: 400, h: 800 });
  const [keyboard, setKeyboard] = useState<HTMLInputElement | null>(null);
  const { setFields, tapPage } = useLiveKeyboard({
    keyboard,
    cssSizeRef,
    send,
    enabled: true,
  });
  useLiveInput({
    canvasRef,
    typing,
    cssSizeRef,
    send,
    onTap: tapPage,
    enabled: true,
  });
  return (
    <>
      <canvas ref={canvasRef} data-testid="page" />
      <div ref={setTyping} />
      {live && <input aria-label="kb" ref={setKeyboard} />}
      <button type="button" onClick={() => setFields([EMAIL, PASSWORD])}>
        fields arrive
      </button>
    </>
  );
}

function openPage() {
  const view = render(<Harness live={false} />);
  view.rerender(<Harness live />);
  fireEvent.click(view.getByText("fields arrive"));
  const page = view.getByTestId("page");
  vi.spyOn(page, "getBoundingClientRect").mockReturnValue(
    new DOMRect(0, 0, 400, 800),
  );
  const tap = (clientX: number, clientY: number) => {
    const touch = { identifier: 1, target: page, clientX, clientY };
    fireEvent.touchStart(page, { touches: [touch] });
    // False when the page cancelled it, so the phone emulates no mouse click of its own.
    return fireEvent.touchEnd(page, { touches: [] });
  };
  const kb = view.getByLabelText("kb") as HTMLInputElement;
  return { page, kb, tap };
}

describe("a phone on the live page", () => {
  beforeEach(() => send.mockClear());

  it("opens the keyboard a field asks for, inside the tap, laid over that field", () => {
    const { kb, tap } = openPage();

    tap(50, 120);

    expect(document.activeElement).toBe(kb);
    expect(kb.inputMode).toBe("email");
    expect(kb.getAttribute("autocomplete")).toBe("username");
    expect([kb.style.left, kb.style.top]).toEqual(["5%", "12.5%"]);
  });

  it("hides what is typed for a password field", () => {
    const { kb, tap } = openPage();

    tap(50, 220);

    expect(kb.type).toBe("password");
    expect(kb.getAttribute("autocomplete")).toBe("current-password");
  });

  it("puts the keyboard away when the tap is on no field", () => {
    const { kb, tap } = openPage();
    tap(50, 120);

    tap(50, 700);

    expect(document.activeElement).not.toBe(kb);
  });

  it("sends a tap as exactly one click where the finger landed", () => {
    const { tap } = openPage();

    const emulated = tap(50, 700);

    expect(emulated).toBe(false);
    expect(send.mock.calls.map(([msg]) => msg)).toMatchObject([
      { event: "mousePressed", x: 50, y: 700, button: "left", clickCount: 1 },
      { event: "mouseReleased", x: 50, y: 700, button: "left", clickCount: 1 },
    ]);
  });

  it("does not click or open the keyboard when the finger dragged", () => {
    const { page, kb } = openPage();
    const at = (clientY: number) => ({
      touches: [{ identifier: 1, target: page, clientX: 50, clientY }],
    });
    fireEvent.touchStart(page, at(120));
    fireEvent.touchMove(page, at(60));
    fireEvent.touchEnd(page, { touches: [] });

    expect(document.activeElement).not.toBe(kb);
    expect(
      send.mock.calls.filter(
        ([msg]) => msg.type === "mouse" && msg.event === "mousePressed",
      ),
    ).toEqual([]);
  });

  it("sends typed text as an addition and an autofill as the whole field", () => {
    const { kb } = openPage();

    fireEvent.input(kb, { target: { value: " a" } });
    fireEvent.input(kb, { target: { value: "me@example.com" } });

    expect(send.mock.calls.map(([msg]) => msg)).toEqual([
      { type: "text", text: "a" },
      { type: "text", text: "me@example.com", replace: true },
    ]);
  });

  it("moves around the page with a hardware keyboard while a field is tapped open", () => {
    const { kb, tap } = openPage();
    tap(100, 120);
    send.mockClear();

    const left = fireEvent.keyDown(kb, { key: "ArrowLeft", keyCode: 37 });
    fireEvent.keyDown(kb, { key: "Tab", keyCode: 9, shiftKey: true });
    fireEvent.keyDown(kb, { key: "a", keyCode: 65 });

    // The page moves, not the hidden input's own caret or focus.
    expect(left).toBe(false);
    const downs = send.mock.calls
      .map(([message]) => message)
      .filter((m) => m.type === "key" && m.event === "keyDown");
    expect(downs).toEqual([
      expect.objectContaining({ key: "ArrowLeft", windowsVirtualKeyCode: 37 }),
      expect.objectContaining({ key: "Tab", modifiers: 8 }),
    ]);
  });
});
