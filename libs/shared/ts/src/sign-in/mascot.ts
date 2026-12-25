/** GAIA's animated file on a canvas: in its everyday look until it is dressed. */

import type { decodeImage, Rive } from "@rive-app/webgl2";
import { colourSettings } from "../mascot/colourSettings";
import type { ComposedLook, PictureSlot } from "../mascot/composeLook";
import type { MascotActivity } from "../mascot/state";

/** A picture as the animated file takes it; the player does not export the type. */
export type MascotPicture = Awaited<ReturnType<typeof decodeImage>>;

/** The animated file and what plays it. */
export interface MascotFiles {
  /** Packed with `gzip -9n`: hosts send a .riv as it is, at nearly three times the size. */
  animation: string;
  /** Rive's player: its code, and where its wasm is served from. The two must be of one build. */
  player: {
    code: Pick<
      typeof import("@rive-app/webgl2"),
      "Alignment" | "Fit" | "Layout" | "Rive" | "RuntimeLoader"
    >;
    wasm: string;
  };
}

/** What GAIA acts out and how it feels, by the animated file's own names. This player puts nothing in its hands, and writes no sign. */
export type Activity = Omit<
  MascotActivity,
  "app" | "dropped" | "paper" | "sign"
>;

export interface MascotHandle {
  act: (activity: Activity) => void;
  /** Where to look, each way from -1 to 1. */
  lookTowards: (x: number, y: number) => void;
  /** Put a look on: its colours, and the pictures that change; null takes one off. */
  wear: (
    look: ComposedLook,
    pictures: ReadonlyMap<PictureSlot, MascotPicture | null>,
  ) => void;
  /** Whether it moves; nobody sees it off screen. */
  run: (isRunning: boolean) => void;
  touch: (
    type: "mousedown" | "mouseup" | "mousemove" | "mouseout",
    at: { clientX: number; clientY: number },
  ) => void;
  /** Match the drawing to the canvas's size on the page. */
  resize: () => void;
  sleep: () => void;
}

async function unpack(url: string): Promise<ArrayBuffer> {
  const file = await fetch(url);
  if (!file.ok || !file.body)
    throw new Error(`GAIA's animation did not load: ${file.status}`);
  const unpacked = file.body.pipeThrough(new DecompressionStream("gzip"));
  return new Response(unpacked).arrayBuffer();
}

async function open(
  canvas: HTMLCanvasElement,
  files: MascotFiles,
): Promise<Rive> {
  const buffer = await unpack(files.animation);
  const { Alignment, Fit, Layout, Rive, RuntimeLoader } = files.player.code;
  RuntimeLoader.setWasmUrl(files.player.wasm);
  RuntimeLoader.setWasmFallbackUrl(null);
  return new Promise((resolve, reject) => {
    const rive = new Rive({
      buffer,
      canvas,
      artboard: "GAIA",
      stateMachine: "Mascot",
      autoplay: true,
      autoBind: true,
      enableRiveAssetCDN: false,
      layout: new Layout({ fit: Fit.Contain, alignment: Alignment.Center }),
      onLoad: () => resolve(rive),
      onLoadError: () => reject(new Error("GAIA's animation did not load")),
    });
  });
}

export async function wakeMascot(
  canvas: HTMLCanvasElement,
  files: MascotFiles,
): Promise<MascotHandle> {
  const rive = await open(canvas, files);
  const settings = rive.viewModelInstance;
  if (!settings) throw new Error("GAIA's animation has no settings");
  rive.resizeDrawingSurfaceToCanvas();

  const setNumber = (name: string, value: number) => {
    const setting = settings.number(name);
    if (setting) setting.value = value;
  };
  const setText = (name: string, value: string) => {
    const setting = settings.string(name);
    if (setting) setting.value = value;
  };
  const setChoice = (name: string, value: string) => {
    const setting = settings.enum(name);
    if (setting) setting.value = value;
  };

  return {
    act: ({ state, sky, mood, date, pixels }) => {
      if (sky) setChoice("weather", sky);
      setNumber("day", date?.day ?? 0);
      setText("month", date?.month ?? "");
      setChoice("state", state);
      setText("mood", mood ?? "");
      setText("face", pixels ?? "");
    },
    lookTowards: (x, y) => {
      setNumber("lookX", x);
      setNumber("lookY", y);
    },
    wear: (look, pictures) => {
      for (const [slot, picture] of pictures) {
        const setting = settings.image(slot);
        if (setting) setting.value = picture;
      }
      for (const [name, colour] of colourSettings(look)) {
        const setting = settings.color(name);
        if (setting) setting.value = colour;
      }
      setNumber("bodySize", look.size);
      setNumber("hat", look.hasHat ? 1 : 0);
      setChoice("eyes", look.eyeStyle);
    },
    run: (isRunning) => {
      if (isRunning) rive.startRendering();
      else rive.stopRendering();
    },
    touch: (type, at) => {
      canvas.dispatchEvent(new MouseEvent(type, at));
    },
    resize: () => rive.resizeDrawingSurfaceToCanvas(),
    sleep: () => rive.cleanup(),
  };
}
