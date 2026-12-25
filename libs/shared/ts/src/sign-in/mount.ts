import { type Door, openDoor, say } from "./door";
import type { MascotFiles } from "./mascot";
import { Opening } from "./opening";
import { type Sounds, setStage } from "./stage";
import { hangWallpaper } from "./wallpaper";

const QUIET: Sounds = { touch: () => undefined };
/** How long a greeting is read for before the page moves on. */
export const GREETING_MS = 1700;

interface SignInPageOptions
  extends Pick<Door, "host" | "isGoogleElsewhere" | "aside"> {
  root: HTMLElement;
  files: MascotFiles;
  /** Said instead of the usual line, when a sign-in elsewhere has just failed. */
  notice: string | undefined;
  /** Signed in, and greeted. */
  onDone: () => void;
  signal: AbortSignal;
}

/** Put the card on a page that already shows it still: it works at once, and comes alive when it has loaded. */
export async function mountSignIn({
  root,
  files,
  notice,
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
  openDoor(door, false, notice);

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
