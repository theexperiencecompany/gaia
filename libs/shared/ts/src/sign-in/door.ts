/**
 * One way in for everybody. Nobody has to know whether they have an account:
 * Google or a six-digit code tells us. Only Google needs a browser, because
 * Google allows nothing else.
 */

import type { SignInHost } from "./host.types";
import { askForServer } from "./server";
import { introduce } from "./title";
import { type Ways, wayInHtml } from "./way-in";
import {
  button,
  type Card,
  clearWords,
  rise,
  say,
  shake,
  wireForm,
} from "./words";

const EMAIL = /^[^\s@]+@[^\s@.]+(?:\.[^\s@.]+)+$/;
const CODE_LENGTH = 6;
/** Semitones each digit of the code climbs, so a finished code is a little tune. */
const CODE_NOTES = [0, 2, 4, 7, 9, 12];

export interface Greeting {
  title: string;
  line: string;
}

export interface Door extends Card {
  host: SignInHost;
  ways: Ways;
  onIn: (greeting: Greeting) => void;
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
  const heading = section.querySelector("h1") as HTMLElement;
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
      if ("server" in to) {
        intro?.stop();
        askForServer(door, to.server, () => openDoor(door, false));
      }
    };
    node.addEventListener("click", take, { signal });
  }
  wireForm(door, section, {
    isReady: (address) => EMAIL.test(address),
    // Nothing moves above them once they start to type.
    onFocus: () => intro?.settle(),
    send: async (address) => {
      const sent = await host.sendCode(address);
      if (!sent.ok) return sent.message;
      intro?.stop();
      askForCode(door, address);
      return null;
    },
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
