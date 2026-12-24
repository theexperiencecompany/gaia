import type { FirstLaunchApi } from "../first-launch-api";
import { clearWords, type Greeting, openDoor, say } from "./door";
import { Opening, SKIP_TO_MS, windowBox } from "./opening";
import { element, gaia, sound } from "./stage";
import { hangWallpaper } from "./wallpaper";

declare global {
  interface Window {
    firstLaunch: FirstLaunchApi;
  }
}

const SPEAKER = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path fill="currentColor" d="M11 5 6.5 9H3v6h3.5l4.5 4z"/>`;
const WAVES = `<path d="M15.5 9a4.2 4.2 0 0 1 0 6M18.5 6.2a8.2 8.2 0 0 1 0 11.6"/></svg>`;
const CROSS = `<path d="m16 9.5 5 5m0-5-5 5"/></svg>`;

const host = window.firstLaunch;
const hush = element("hush");

function drawHush(): void {
  hush.innerHTML = SPEAKER + (sound.isOn ? WAVES : CROSS);
  hush.setAttribute("aria-label", sound.isOn ? "Mute" : "Unmute");
}

function isTyping(event: Event): boolean {
  return event.target instanceof HTMLInputElement;
}

/** They are in. GAIA goes to its place in the menu bar, and the app opens. */
async function goHome(opening: Opening, greeting: Greeting): Promise<void> {
  sound.touch("done", 0.35);
  opening.hop(620);
  gaia.rest({ mood: "beam" });
  say(greeting.title, greeting.line);
  const home = await host.getHome();
  await opening.clock.wait(2300);
  clearWords();
  document.body.classList.add("leaving");
  sound.stopMusic(4);
  await opening.leaveFor(home);
  host.finish();
}

function listen(opening: Opening): void {
  const skip = () => {
    if (!opening.canSkip()) return;
    opening.clock.skipTo(SKIP_TO_MS);
    sound.startMusic(SKIP_TO_MS / 1000);
  };
  addEventListener("pointerdown", (event) => {
    if (!(event.target instanceof HTMLButtonElement)) skip();
  });
  addEventListener("keydown", (event) => {
    if (event.key === "Escape") host.leave();
    if (!isTyping(event) && [" ", "Enter"].includes(event.key)) skip();
  });
  element("later").addEventListener("click", () => host.leave());
  hush.addEventListener("click", () => {
    sound.toggle();
    drawHush();
  });
  // The music steps back for as long as there is something to type.
  addEventListener("focusin", (event) => sound.stepBack(isTyping(event)));
  addEventListener("focusout", () => sound.stepBack(false));
  gaia.onTouch = () => {
    opening.hop(430);
    sound.touch("tap", 0.4);
  };
}

async function start(): Promise<void> {
  const [url, from] = await Promise.all([
    host.getWallpaper(),
    host.getPointer(),
    gaia.wake(),
    sound.load(),
    document.fonts.load("600 20px Aeonik"),
  ]);
  const wallpaper = await hangWallpaper(url);
  drawHush();
  element("words").style.setProperty("--top", `${windowBox().y}px`);
  host.ready();

  const opening = new Opening(from, wallpaper);
  let isIn = false;
  const enter = (greeting: Greeting) => {
    if (isIn) return;
    isIn = true;
    goHome(opening, greeting).catch(console.error);
  };
  host.onSignedIn(() => enter({ title: "You’re in", line: "Let’s go." }));
  listen(opening);
  const isStill = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const startAt = isStill ? SKIP_TO_MS : 0;
  opening.clock.skipTo(startAt);
  sound.startMusic(startAt / 1000);
  await opening.play();
  openDoor({ onWait: (on) => opening.wait(on), onIn: enter }, !isStill);
}

start().catch((error: unknown) => {
  // Without its opening the app still has to open.
  console.error("[FirstLaunch] The opening failed:", error);
  host.leave();
});
