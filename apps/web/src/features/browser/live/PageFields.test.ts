// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import type { BrowserLiveInputMessage } from "@/types/features/browserTaskTypes";
import { PageFields } from "./PageFields";
import { PagePictures } from "./PagePictures";
import type { PageField } from "./wire.types";

const NAME: PageField = {
  id: 7,
  x: 10,
  y: 20,
  width: 200,
  height: 40,
  stuck: false,
  focused: false,
  kind: "line",
  type: "text",
  inputmode: "",
  autocomplete: "",
  value: "",
  font: "normal 400 14px / 20px Arial",
  color: "rgb(1, 2, 3)",
  paper: "rgb(250, 250, 250)",
  spacing: "normal",
  align: "start",
  padding: "0px",
  borders: [1, 1, 1, 1],
  radius: "4px",
};

let content: HTMLElement;
let sent: BrowserLiveInputMessage[];

function fieldsOn(touch: boolean, ...fields: PageField[]) {
  const live = new PageFields(
    content,
    document.createElement("div"),
    touch,
    (message) => sent.push(message),
  );
  live.update(fields);
  return live;
}

const box = () => content.querySelector("input") as HTMLInputElement;

/** What a browser does when an edit leaves this text. */
function edit(value: string, inputType = "insertText") {
  box().value = value;
  box().dispatchEvent(new InputEvent("input", { inputType }));
}

beforeEach(() => {
  vi.useFakeTimers();
  content = document.createElement("div");
  document.body.append(content);
  sent = [];
});
afterEach(() => {
  vi.useRealTimers();
  content.remove();
});

it("tells the page each letter a phone types, and an erased one as Backspace", () => {
  fieldsOn(true, NAME);
  box().focus();

  edit("A");
  edit("Ad");
  edit("A", "deleteContentBackward");

  expect(sent.slice(0, 2)).toEqual([
    { type: "text", text: "A", field: 7, paste: false },
    { type: "text", text: "d", field: 7, paste: false },
  ]);
  expect(sent.slice(2)).toMatchObject([
    { type: "key", event: "keyDown", key: "Backspace" },
    { type: "key", event: "keyUp", key: "Backspace" },
  ]);
});

it("replaces the whole text when autocorrect changed what was already typed", () => {
  fieldsOn(true, NAME);
  edit("teh");
  sent = [];

  edit("the ", "insertReplacementText");

  expect(sent).toEqual([
    { type: "text", text: "the ", field: 7, replace: true, edited: true },
  ]);
});

it("sends a laptop's key once: as the key, not again as the edit it makes here", () => {
  fieldsOn(false, NAME);
  box().focus();

  box().dispatchEvent(new KeyboardEvent("keydown", { key: "A", code: "KeyA" }));
  edit("A");

  expect(sent).toMatchObject([{ type: "key", event: "keyDown", text: "A" }]);
});

it("leaves Tab and Enter to the page, and never lets them act here", () => {
  fieldsOn(false, NAME);
  for (const key of ["Tab", "Enter"]) {
    const press = new KeyboardEvent("keydown", { key, cancelable: true });
    box().dispatchEvent(press);
    expect(press.defaultPrevented).toBe(true);
  }
  expect(sent).toMatchObject([{ key: "Tab" }, { key: "Enter", text: "\r" }]);
});

it("shows its own text only while it is typed in, and takes the page's once typing rests", () => {
  const live = fieldsOn(true, NAME);
  expect(box().style.color).toBe("transparent");
  box().focus();
  expect(box().style.color).toBe("rgb(1, 2, 3)");

  edit("4242");
  live.update([{ ...NAME, value: "42" }]);
  // The page is a trip behind: what it says of an older letter must not eat the newer ones.
  expect(box().value).toBe("4242");

  vi.advanceTimersByTime(1000);
  live.update([{ ...NAME, value: "4242 " }]);
  expect(box().value).toBe("4242 ");
});

it("never shows a password the page holds, and lets the device fill one in", () => {
  fieldsOn(true, { ...NAME, type: "password", value: null });

  expect(box().type).toBe("password");
  expect(box().autocomplete).toBe("current-password");
  expect(box().value).toBe("");
});

it("follows the page's focus on a laptop, and opens no keyboard unasked on a phone", () => {
  fieldsOn(false, { ...NAME, focused: true });
  expect(document.activeElement).toBe(box());
  content.replaceChildren();

  fieldsOn(true, { ...NAME, focused: true });
  expect(document.activeElement).not.toBe(box());
});

it("takes a field away with the page's own", () => {
  const live = fieldsOn(false, NAME);
  live.update([]);
  expect(box()).toBeNull();
});

it.each([
  ["", "username"],
  ["username webauthn", "username"],
  ["off", "username"],
])(
  "offers saved sign-ins for a name above its password (%j)",
  (said, offered) => {
    const live = fieldsOn(
      true,
      { ...NAME, autocomplete: said },
      { ...NAME, id: 8, y: 80, type: "password" },
    );
    const [name, password] = content.querySelectorAll("input");
    expect(name.autocomplete).toBe(offered);
    expect(password.autocomplete).toBe("current-password");
    expect(name.getAttribute("form")).toBe(password.getAttribute("form"));
    live.clear();
  },
);

it("offers nothing for a field that is no sign-in", () => {
  fieldsOn(true, NAME);
  expect(box().autocomplete).toBe("off");
});

it("keeps what is typed in, and the sign-in it belongs to, when a new picture lands", () => {
  const scroller = document.createElement("div");
  const pictures = new PagePictures(scroller);
  scroller.append(pictures.content, pictures.held);
  document.body.append(scroller);
  const live = new PageFields(pictures.content, pictures.held, true, (m) =>
    sent.push(m),
  );
  live.update([
    { ...NAME, stuck: true },
    { ...NAME, id: 8, stuck: true, type: "password" },
  ]);
  pictures.clear();
  const [name, password] = scroller.querySelectorAll("input");
  expect(name.form).not.toBeNull();
  expect(password.form).toBe(name.form);
  scroller.remove();
});
