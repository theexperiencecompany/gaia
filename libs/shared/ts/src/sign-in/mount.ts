import { type Door, wireDoor } from "./door";
import type { ServerHost } from "./host.types";
import type { MascotFiles } from "./mascot.types";
import { Opening } from "./opening";
import { askForServer } from "./server";
import { type Sounds, setStage } from "./stage";
import { hangWallpaper } from "./wallpaper";
import { say } from "./words";

const QUIET: Sounds = { touch: () => undefined };
/** How long a greeting is read for before the page moves on. */
export const GREETING_MS = 1700;

interface SignInPageOptions extends Pick<Door, "host" | "ways"> {
  /** Shows the card still, with its way in (way-in.ts) already in place. */
  root: HTMLElement;
  files: MascotFiles;
  /** Start by asking for a server; the page then comes without a way in. */
  server?: { host: ServerHost; onBack: () => void } | undefined;
  /** Signed in, and greeted. */
  onDone: () => void;
  signal: AbortSignal;
}

/** Make a card the page already shows work, at once; it comes alive when the animation has loaded. */
export async function mountSignIn({
  root,
  files,
  server,
  onDone,
  signal,
  ...rest
}: SignInPageOptions): Promise<void> {
  const stage = setStage(root, files, QUIET, signal);
  let opening: Opening | null = null;
  const door: Door = {
    ...rest,
    stage,
    onWait: (isWaiting) => opening?.wait(isWaiting),
    onIn: ({ title, line }) => {
      say(stage, title, line);
      opening?.hop(620);
      stage.gaia.rest({ mood: "beam" });
      setTimeout(() => !signal.aborted && onDone(), GREETING_MS);
    },
  };
  if (server) askForServer(door, server.host, server.onBack);
  else
    wireDoor(door, root.querySelector(".words section") as HTMLElement, false);

  const [wallpaper] = await Promise.all([
    hangWallpaper(null),
    stage.gaia.wake(),
  ]);
  if (signal.aborted) return;
  opening = new Opening(stage, { x: 0, y: 0 }, wallpaper);
  opening.settle();
  addEventListener("resize", () => opening?.fit(), { signal });
  stage.gaia.onTouch = () => opening?.hop(430);
  root.classList.add("is-alive");
}
