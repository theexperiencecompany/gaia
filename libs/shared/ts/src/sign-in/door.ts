/**
 * One way in for everybody. Nobody has to know whether they have an account:
 * Google or a six-digit code tells us. Only Google needs a browser, because
 * Google allows nothing else.
 */

import type { SignInHost } from "./host.types";
import { EASE, type Stage } from "./stage";
import { introduce, sayAnything } from "./title";

const GOOGLE_LOGO = `<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true"><path fill="#4285F4" d="M23.5 12.27c0-.85-.08-1.67-.22-2.45H12v4.64h6.45a5.52 5.52 0 0 1-2.39 3.62v3h3.87c2.26-2.09 3.57-5.16 3.57-8.81z"/><path fill="#34A853" d="M12 24c3.24 0 5.96-1.07 7.93-2.92l-3.87-3c-1.07.72-2.44 1.15-4.06 1.15-3.13 0-5.78-2.11-6.72-4.95h-4v3.1A12 12 0 0 0 12 24z"/><path fill="#FBBC05" d="M5.28 14.28a7.2 7.2 0 0 1 0-4.56v-3.1h-4a12 12 0 0 0 0 10.76l4-3.1z"/><path fill="#EA4335" d="M12 4.77c1.77 0 3.35.61 4.6 1.8l3.42-3.42A11.5 11.5 0 0 0 12 0 12 12 0 0 0 1.28 6.62l4 3.1C6.22 6.88 8.87 4.77 12 4.77z"/></svg>`;
const ARROW = `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>`;
const EMAIL = /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/;
const CODE_LENGTH = 6;
/** Semitones each digit of the code climbs, so a finished code is a little tune. */
const CODE_NOTES = [0, 2, 4, 7, 9, 12];
const LINE = "Work, life, all of it. I’ll get it done.";

export interface Greeting {
  title: string;
  line: string;
}

export interface Door {
  stage: Stage;
  host: SignInHost;
  /** Google opens in another window, so this one says what it waits for. */
  isGoogleElsewhere: boolean;
  /** A quiet way out, under the window. */
  aside: { label: string; act: () => void };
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
  [...node.children].forEach((part, i) => {
    part.animate(
      [
        { opacity: 0, transform: "translateY(8px)", filter: "blur(6px)" },
        { opacity: 1, transform: "none", filter: "blur(0)" },
      ],
      { duration: 850, delay: 180 + i * 110, easing: EASE, fill: "backwards" },
    );
  });
  return { heading, text };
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

function terms({ openPage }: SignInHost): HTMLElement {
  const node = document.createElement("div");
  node.className = "terms";
  node.append(
    "By continuing you agree to the ",
    button("to-page", "Terms", () => openPage("terms")),
    " and ",
    button("to-page", "Privacy Policy", () => openPage("privacy")),
  );
  return node;
}

/** The way in. `isFirst` has GAIA introduce itself before it settles. */
export function openDoor(door: Door, isFirst: boolean, line = LINE): void {
  const { stage, host, aside } = door;
  const { gaia, sounds } = stage;
  door.onWait(false);
  const form = document.createElement("form");
  form.noValidate = true;
  form.innerHTML = `<input type="email" placeholder="or your email" autocomplete="email" spellcheck="false" aria-label="Your email"><button aria-label="Continue">${ARROW}</button>`;
  const email = form.querySelector("input") as HTMLInputElement;
  const go = form.querySelector("button") as HTMLButtonElement;
  const google = button("main", `${GOOGLE_LOGO}Continue with Google`, () => {
    intro?.stop();
    sounds.touch("next", 0.3);
    if (door.isGoogleElsewhere) waitForGoogle(door);
    else door.onWait(true);
    host.signInWithGoogle();
  });
  const box = document.createElement("div");
  box.className = "door";
  box.append(google, form, terms(host));
  const { heading, text } = say(
    stage,
    "",
    line,
    box,
    button("own", aside.label, aside.act),
  );
  const intro = isFirst ? introduce(heading, gaia) : null;
  if (!intro) sayAnything(heading);

  email.addEventListener("focus", () => {
    // Nothing moves above them once they start to type.
    intro?.settle();
    follow(stage, email);
  });
  email.addEventListener("input", () => {
    follow(stage, email);
    form.classList.toggle("ok", EMAIL.test(email.value));
  });
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (go.disabled) return;
    const address = email.value.trim();
    if (!EMAIL.test(address)) {
      shake(form);
      gaia.act({ mood: "surprised" }, 900);
      return;
    }
    go.disabled = true;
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
        go.disabled = false;
        text.textContent = sent.message;
        shake(form);
      })
      .catch(console.error);
  });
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
