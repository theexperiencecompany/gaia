import "@gaia/shared/sign-in/style.css";
import {
  type Door,
  type Greeting,
  openDoor,
  waitForGoogle,
} from "@gaia/shared/sign-in/door";
import animation from "@gaia/shared/sign-in/gaia.riv.gz?url";
import { GREETING_MS } from "@gaia/shared/sign-in/mount";
import { Opening, SKIP_TO_MS } from "@gaia/shared/sign-in/opening";
import { setStage } from "@gaia/shared/sign-in/stage";
import { hangWallpaper } from "@gaia/shared/sign-in/wallpaper";
import { clearWords, say } from "@gaia/shared/sign-in/words";
import * as code from "@rive-app/webgl2";
import wasm from "@rive-app/webgl2/rive.wasm?url";
import type { FirstLaunchApi } from "../first-launch-api";
import { Sound } from "./sound";

declare global {
  interface Window {
    firstLaunch: FirstLaunchApi;
  }
}

const SPEAKER = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path fill="currentColor" d="M11 5 6.5 9H3v6h3.5l4.5 4z"/>`;
const WAVES = `<path d="M15.5 9a4.2 4.2 0 0 1 0 6M18.5 6.2a8.2 8.2 0 0 1 0 11.6"/></svg>`;
const CROSS = `<path d="m16 9.5 5 5m0-5-5 5"/></svg>`;

const host = window.firstLaunch;
const sound = new Sound();
const stage = setStage(
  document.querySelector("#sign-in") as HTMLElement,
  { animation, player: { code, wasm } },
  sound,
  // The page lives exactly as long as its window.
  new AbortController().signal,
);
const { gaia } = stage;
const hush = document.querySelector("#hush") as HTMLButtonElement;
/** The first time it is the opening, over the whole screen; later the same page is a window. */
const query = new URLSearchParams(location.search);
const isWindow = query.get("as") === "window";
/** The opening gave way to this window when it opened Google in the browser. */
const isWaiting = query.get("waiting") === "google";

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
  say(stage, greeting.title, greeting.line);
  if (isWindow) {
    await opening.clock.wait(GREETING_MS);
    host.finish();
    return;
  }
  const home = await host.getHome();
  await opening.clock.wait(2300);
  clearWords(stage.words);
  document.body.classList.add("leaving");
  sound.stopMusic(4);
  await opening.leaveFor(home);
  host.finish();
}

function listen(opening: Opening): void {
  const skip = () => {
    if (!opening.canSkip()) return;
    opening.clock.skipTo(SKIP_TO_MS);
    if (!isWindow) sound.startMusic(SKIP_TO_MS / 1000);
  };
  addEventListener("pointerdown", (event) => {
    if (!(event.target instanceof HTMLButtonElement)) skip();
  });
  addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !isWindow) host.skip();
    if (!isTyping(event) && [" ", "Enter"].includes(event.key)) skip();
  });
  addEventListener("resize", () => opening.fit());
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
    document.fonts.load('600 20px "Gaia Soft"'),
  ]);
  const wallpaper = await hangWallpaper(url);
  drawHush();
  document.body.classList.toggle("window", isWindow);
  host.ready();

  const opening = new Opening(stage, from, wallpaper);
  let isIn = false;
  const enter = (greeting: Greeting) => {
    if (isIn) return;
    isIn = true;
    goHome(opening, greeting).catch(console.error);
  };
  host.onSignedIn(() => enter({ title: "You’re in", line: "Let’s go." }));
  listen(opening);
  const isStill =
    isWindow || matchMedia("(prefers-reduced-motion: reduce)").matches;
  const startAt = isStill ? SKIP_TO_MS : 0;
  opening.clock.skipTo(startAt);
  if (!isWindow) sound.startMusic(startAt / 1000);
  await opening.play();
  const door: Door = {
    stage,
    host,
    ways: {
      google: { act: () => host.signInWithGoogle() },
      terms: { act: () => host.openPage("terms") },
      privacy: { act: () => host.openPage("privacy") },
      aside: {
        label: "Use my own server",
        // The window only opens on GAIA Cloud: a chosen server has its own sign-in.
        server: { current: null, connect: host.connectServer },
      },
    },
    onWait: (isOn) => opening.wait(isOn),
    onIn: enter,
  };
  if (isIn) return;
  if (isWaiting) waitForGoogle(door);
  else openDoor(door, !isStill);
}

start().catch((error: unknown) => {
  // Without this page people still have to be able to sign in.
  console.error("[FirstLaunch] The sign-in page failed:", error);
  host.fail();
});
