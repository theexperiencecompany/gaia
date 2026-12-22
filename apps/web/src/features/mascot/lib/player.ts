import {
  Alignment,
  Fit,
  Layout,
  Rive,
  RiveFile,
  RuntimeLoader,
  type ViewModelInstance,
} from "@rive-app/webgl2";
import type { MascotLook } from "@/features/mascot/config/mascot";
import {
  type ComposedLook,
  composeLook,
  type PictureSlot,
} from "@/features/mascot/utils/composeLook";
import type { MascotActivity } from "@/features/mascot/utils/mascotState";
import { pictureFor } from "./pictures";

const FILE_URL = new URL("../assets/gaia-mascot.riv", import.meta.url).href;
RuntimeLoader.setWasmUrl(
  new URL("@rive-app/webgl2/rive.wasm", import.meta.url).href,
);
RuntimeLoader.setWasmFallbackUrl(null);

/** The glow is laid over the screen, so it is never solid. */
const GLOW_ALPHA = 140;

let file: Promise<RiveFile> | null = null;

/** The animated file, parsed once and shared by every GAIA on the page. */
function sharedFile(): Promise<RiveFile> {
  file ??= new Promise<RiveFile>((resolve, reject) => {
    const loading = new RiveFile({
      src: FILE_URL,
      enableRiveAssetCDN: false,
      onLoad: () => {
        // Held for the page's life, so closing the last GAIA never unloads it.
        loading.getInstance();
        resolve(loading);
      },
      onLoadError: () => reject(new Error("GAIA's animation did not load")),
    });
    loading.init().catch(reject);
  }).catch((error: unknown) => {
    file = null;
    throw error;
  });
  return file;
}

function setColour(
  settings: ViewModelInstance,
  name: string,
  hex: string | null,
): void {
  const at = (index: number) =>
    Number.parseInt((hex ?? "#000000").slice(index, index + 2), 16);
  const solid = name === "eyeGlow" ? GLOW_ALPHA : 255;
  settings.color(name)?.argb(hex ? solid : 0, at(1), at(3), at(5));
}

function setNumber(settings: ViewModelInstance, name: string, value: number) {
  const setting = settings.number(name);
  if (setting) setting.value = value;
}

function setChoice(settings: ViewModelInstance, name: string, value: string) {
  const setting = settings.enum(name);
  if (setting) setting.value = value;
}

function setText(settings: ViewModelInstance, name: string, value: string) {
  const setting = settings.string(name);
  if (setting) setting.value = value;
}

/** One living GAIA on a canvas. */
export interface MascotPlayer {
  setLook: (look: MascotLook) => Promise<void>;
  setActivity: (activity: MascotActivity) => void;
  /** Where to look, each from -1 to 1 away from its middle. */
  lookTowards: (x: number, y: number) => void;
  /** Hold one plain face, for a still. */
  holdStill: () => void;
  setRunning: (running: boolean) => void;
  destroy: () => void;
}

function open(canvas: HTMLCanvasElement, riveFile: RiveFile): Promise<Rive> {
  return new Promise((resolve, reject) => {
    const rive = new Rive({
      riveFile,
      canvas,
      artboard: "GAIA",
      stateMachines: "Mascot",
      autoplay: true,
      autoBind: true,
      // One WebGL context draws every GAIA: browsers drop contexts past a handful.
      useOffscreenRenderer: true,
      isTouchScrollEnabled: true,
      layout: new Layout({ fit: Fit.Contain, alignment: Alignment.Center }),
      onLoad: () => resolve(rive),
      onLoadError: () => reject(new Error("GAIA's animation did not open")),
    });
  });
}

function dress(
  settings: ViewModelInstance,
  look: ComposedLook,
  pictures: ReadonlyArray<
    readonly [PictureSlot, Awaited<ReturnType<typeof pictureFor>>]
  >,
): void {
  for (const [slot, picture] of pictures) {
    const setting = settings.image(slot);
    if (setting) setting.value = picture;
  }
  for (const [name, hex] of Object.entries(look.colours))
    setColour(settings, name, hex);
  setNumber(settings, "bodySize", look.size);
  setNumber(settings, "hat", look.hasHat ? 1 : 0);
  setChoice(settings, "eyes", look.eyeStyle);
}

/** Bring a GAIA to life on a canvas. */
export async function createMascotPlayer(
  canvas: HTMLCanvasElement,
): Promise<MascotPlayer> {
  const rive = await open(canvas, await sharedFile());
  const settings = rive.viewModelInstance;
  if (!settings) throw new Error("GAIA's animation has no settings");
  rive.resizeDrawingSurfaceToCanvas();
  let newestLook = 0;
  let destroyed = false;

  return {
    setLook: async (look) => {
      const mine = ++newestLook;
      const composed = composeLook(look);
      const slots = Object.keys(composed.pictures) as PictureSlot[];
      const pictures = await Promise.all(
        slots.map(
          async (slot) =>
            [slot, await pictureFor(slot, composed.pictures[slot])] as const,
        ),
      );
      // A look picked while this one loaded is the one to show.
      if (destroyed || mine !== newestLook) return;
      dress(settings, composed, pictures);
    },
    setActivity: ({ state, sky, date }) => {
      if (sky) setChoice(settings, "weather", sky);
      setNumber(settings, "day", date?.day ?? 0);
      setText(settings, "month", date?.month ?? "");
      setChoice(settings, "state", state);
    },
    lookTowards: (x, y) => {
      setNumber(settings, "lookX", x);
      setNumber(settings, "lookY", y);
    },
    holdStill: () => setText(settings, "mood", "neutral"),
    setRunning: (running) => {
      if (running) rive.startRendering();
      else rive.stopRendering();
    },
    destroy: () => {
      destroyed = true;
      rive.cleanup();
    },
  };
}
