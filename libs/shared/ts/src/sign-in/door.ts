/**
 * One way in for everybody. Nobody has to know whether they have an account:
 * Google or a six-digit code tells us. Only Google needs a browser, because
 * Google allows nothing else.
 */

import type { SignInHost } from "./host.types";
import { EASE, type Stage } from "./stage";
import { introduce } from "./title";
import { type Ways, wayInHtml } from "./way-in";

const EMAIL = /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/;
const CODE_LENGTH = 6;
/** Semitones each digit of the code climbs, so a finished code is a little tune. */
const CODE_NOTES = [0, 2, 4, 7, 9, 12];

export interface Greeting {
  title: string;
  line: string;
}

export interface Door {
  stage: Stage;
  host: SignInHost;
  ways: Ways;
  /** Something elsewhere has to happen first: Google, or an email arriving. */
  onWait: (isWaiting: boolean) => void;
  onIn: (greeting: Greeting) => void;
}

/** Put one thing in the window; what was there fades as it arrives. */
export function say(
  { words }: Stage,
  title: string,
  line: string,
  ...more: HTMLElement[]
) {
  clearWords(words);
  const node = document.createElement("section");
  const heading = document.createElement("h1");
  const text = document.createElement("p");
  heading.textContent = title;
  text.textContent = line;
  text.setAttribute("role", "status");
  node.append(heading, text, ...more);
  words.append(node);
  rise(node);
  return { heading, text };
}

/** Its parts come into focus one after the other. */
function rise(section: HTMLElement): void {
  [...section.children].forEach((part, i) => {
    part.animate(
      [
        { opacity: 0, transform: "translateY(8px)", filter: "blur(6px)" },
        { opacity: 1, transform: "none", filter: "blur(0)" },
      ],
      { duration: 850, delay: 180 + i * 110, easing: EASE, fill: "backwards" },
    );
  });
}

export function clearWords(words: HTMLElement): void {
  for (const old of words.querySelectorAll<HTMLElement>("section")) {
    old.inert = true;
    old
      .animate([{ opacity: 1 }, { opacity: 0, filter: "blur(6px)" }], {
        duration: 240,
        easing: "ease-out",
        fill: "forwards",
      })
      .finished.then(() => old.remove(), console.error);
  }
}

function button(className: string, html: string, onClick: () => void) {
  const node = document.createElement("button");
  node.type = "button";
  node.className = className;
  node.innerHTML = html;
  node.addEventListener("click", onClick);
  return node;
}

function shake(node: HTMLElement): void {
  node.animate(
    [
      { translate: "0" },
      { translate: "-5px" },
      { translate: "4px" },
      { translate: "0" },
    ],
    { duration: 260 },
  );
}

/** GAIA reads along as they type. */
function follow({ gaia }: Stage, field: HTMLInputElement): void {
  const { left, top, width, height } = field.getBoundingClientRect();
  const typed = Math.min(width - 70, field.value.length * 8.2);
  gaia.lookAt(left + 24 + typed, top + height / 2, 1600);
}

/** The way in. `isFirst` has GAIA introduce itself before it settles. */
export function openDoor(door: Door, isFirst: boolean): void {
  const { words } = door.stage;
  clearWords(words);
  const section = document.createElement("section");
  section.innerHTML = wayInHtml(door.ways);
  words.append(section);
  rise(section);
  wireDoor(door, section, isFirst);
}

/** Make a way in work, whether it was just opened here or came with the page. */
export function wireDoor(
  door: Door,
  section: HTMLElement,
  isFirst: boolean,
): void {
  const { stage, host, ways } = door;
  const { gaia, sounds, signal } = stage;
  const find = <T extends HTMLElement>(selector: string) =>
    section.querySelector(selector) as T;
  const heading = find("h1");
  const text = find("p");
  const form = find<HTMLFormElement>("form");
  const email = find<HTMLInputElement>("form input");
  const go = find<HTMLButtonElement>("form button");
  door.onWait(false);
  const intro = isFirst ? introduce(heading, gaia) : null;

  for (const node of section.querySelectorAll<HTMLElement>("[data-way]")) {
    const name = node.dataset["way"] as keyof Ways;
    const to = ways[name];
    const take = () => {
      if (name === "google") {
        intro?.stop();
        sounds.touch("next", 0.3);
        if ("act" in to) waitForGoogle(door);
        else door.onWait(true);
      }
      if ("act" in to) to.act();
    };
    node.addEventListener("click", take, { signal });
  }

  const typed = () => {
    follow(stage, email);
    form.classList.toggle("ok", EMAIL.test(email.value));
  };
  const setBusy = (isBusy: boolean) => {
    go.disabled = isBusy;
    form.classList.toggle("busy", isBusy);
  };
  setBusy(false);
  // They may have typed before this script arrived.
  if (email.value) typed();
  email.addEventListener("input", typed, { signal });
  email.addEventListener(
    "focus",
    () => {
      // Nothing moves above them once they start to type.
      intro?.settle();
      follow(stage, email);
    },
    { signal },
  );
  form.addEventListener(
    "submit",
    (event) => {
      event.preventDefault();
      if (go.disabled) return;
      const address = email.value.trim();
      if (!EMAIL.test(address)) {
        shake(form);
        gaia.act({ mood: "surprised" }, 900);
        return;
      }
      setBusy(true);
      door.onWait(true);
      host
        .sendCode(address)
        .then((sent) => {
          if (sent.ok) {
            intro?.stop();
            askForCode(door, address);
            return;
          }
          door.onWait(false);
          setBusy(false);
          text.textContent = sent.message;
          shake(form);
        })
        .catch(console.error);
    },
    { signal },
  );
}

/** Google is open in their browser; how that ends arrives from outside. */
export function waitForGoogle(door: Door): void {
  const back = button("plain", "Go back", () => openDoor(door, false));
  say(
    door.stage,
    "Pick your account",
    "I opened Google in your browser.",
    back,
  );
  door.onWait(true);
  door.stage.gaia.rest({ mood: "content" });
}

function askForCode(door: Door, email: string): void {
  const { stage, host } = door;
  const { gaia, sounds } = stage;
  sounds.touch("next", 0.3);
  const row = document.createElement("div");
  row.className = "code";
  row.innerHTML = `<input inputmode="numeric" autocomplete="one-time-code" maxlength="${CODE_LENGTH}" aria-label="Six digit code">${"<i></i>".repeat(CODE_LENGTH)}`;
  const field = row.querySelector("input") as HTMLInputElement;
  const cells = [...row.querySelectorAll("i")];
  const back = button("plain", "Use something else", () =>
    openDoor(door, false),
  );
  const box = document.createElement("div");
  box.className = "door";
  box.append(row, back);
  const { text } = say(
    stage,
    "Check your email",
    `Six digits, sent to ${email}`,
    box,
  );
  door.onWait(true);
  gaia.rest({ mood: "neutral" });

  const show = () => {
    const typed = field.value;
    cells.forEach((cell, i) => {
      cell.textContent = typed[i] ?? "";
      cell.className = "";
      if (i < typed.length) cell.className = "on";
      else if (i === typed.length) cell.className = "now";
    });
    const cell = cells[Math.min(CODE_LENGTH - 1, typed.length)];
    const at = cell?.getBoundingClientRect();
    if (at) gaia.lookAt(at.left, at.top, 1600);
  };
  const refuse = (message: string) => {
    row.classList.remove("done");
    field.disabled = false;
    field.value = "";
    text.textContent = message;
    shake(row);
    show();
    field.focus();
  };
  field.addEventListener("input", () => {
    field.value = field.value.replace(/\D/g, "").slice(0, CODE_LENGTH);
    show();
    const digits = field.value.length;
    if (digits > 0) sounds.touch("tap", 0.22, CODE_NOTES[digits - 1]);
    if (digits < CODE_LENGTH) return;
    field.disabled = true;
    row.classList.add("done");
    host
      .checkCode(email, field.value)
      .then((checked) => {
        if (!checked.ok) {
          refuse(checked.message);
          return;
        }
        door.onWait(false);
        door.onIn(
          checked.isNewUser
            ? { title: "Nice to meet you", line: "Let’s get you set up." }
            : { title: "Welcome back", line: "What’s first?" },
        );
      })
      .catch(console.error);
  });
  show();
  setTimeout(() => field.focus(), 60);
}
