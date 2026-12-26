/** What every view of the card is made of: words that come and go, a button, a one-line form. */

import { EASE, type Stage } from "./stage";

/** A card with something on it. */
export interface Card {
  stage: Stage;
  /** Something elsewhere has to happen first: Google, an email arriving, a server answering. */
  onWait: (isWaiting: boolean) => void;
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
  return { section: node, text };
}

/** Its parts come into focus one after the other. */
export function rise(section: HTMLElement): void {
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

export function button(className: string, html: string, onClick: () => void) {
  const node = document.createElement("button");
  node.type = "button";
  node.className = className;
  node.innerHTML = html;
  node.addEventListener("click", onClick);
  return node;
}

export function shake(node: HTMLElement): void {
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

interface LineForm {
  isReady: (value: string) => boolean;
  /** Null when it went through, else what to tell the person. */
  send: (value: string) => Promise<string | null>;
  onFocus?: () => void;
}

/** Make a form of one field (way-in.ts) work. Its section's status line says what went wrong. */
export function wireForm(
  { stage, onWait }: Card,
  section: HTMLElement,
  { isReady, send, onFocus }: LineForm,
): void {
  const { gaia, signal } = stage;
  const form = section.querySelector("form") as HTMLFormElement;
  const field = form.querySelector("input") as HTMLInputElement;
  const go = form.querySelector("button") as HTMLButtonElement;
  const text = section.querySelector("[role=status]") as HTMLElement;

  const typed = () => {
    follow(stage, field);
    form.classList.toggle("ok", isReady(field.value.trim()));
  };
  const setBusy = (isBusy: boolean) => {
    go.disabled = isBusy;
    form.classList.toggle("busy", isBusy);
  };
  const focused = () => {
    onFocus?.();
    follow(stage, field);
  };
  const submit = async (event: Event) => {
    event.preventDefault();
    if (go.disabled) return;
    const value = field.value.trim();
    if (!isReady(value)) {
      shake(form);
      gaia.act({ mood: "surprised" }, 900);
      return;
    }
    setBusy(true);
    onWait(true);
    const refusal = await send(value);
    if (refusal === null) return;
    onWait(false);
    setBusy(false);
    text.textContent = refusal;
    shake(form);
  };
  setBusy(false);
  // They may have typed before this script arrived.
  if (field.value) typed();
  field.addEventListener("input", typed, { signal });
  field.addEventListener("focus", focused, { signal });
  form.addEventListener(
    "submit",
    (event) => {
      submit(event).catch(console.error);
    },
    { signal },
  );
}
