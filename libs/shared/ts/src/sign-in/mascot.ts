/** GAIA's animated file on a canvas: in its everyday look until it is dressed. */

import type { Rive } from "@rive-app/webgl2";
import { colourSettings } from "../mascot/colourSettings";
import type { MascotFiles, MascotHandle } from "./mascot.types";

/** How GAIA Cloud labels an animation it sends unpacked, the browser having undone a tighter packing. */
const UNPACKED_TYPE = "application/x-rive";

async function unpack(url: string): Promise<ArrayBuffer> {
  const file = await fetch(url);
  if (!file.ok || !file.body)
    throw new Error(`GAIA's animation did not load: ${file.status}`);
  if (file.headers.get("content-type") === UNPACKED_TYPE)
    return file.arrayBuffer();
  const unpacked = file.body.pipeThrough(new DecompressionStream("gzip"));
  return new Response(unpacked).arrayBuffer();
}

const unpacked = new Map<string, Promise<ArrayBuffer>>();

/** One download for every GAIA on the page. */
function animation(url: string): Promise<ArrayBuffer> {
  const known = unpacked.get(url);
  if (known) return known;
  const file = unpack(url);
  unpacked.set(url, file);
  // A failed download must not be what the next one gets.
  file.catch(() => unpacked.delete(url));
  return file;
}

async function open(
  canvas: HTMLCanvasElement,
  files: MascotFiles,
): Promise<Rive> {
  const { Alignment, Fit, Layout, Rive, RuntimeLoader } = files.player.code;
  RuntimeLoader.setWasmUrl(files.player.wasm);
  RuntimeLoader.setWasmFallbackUrl(null);
  // Together: the player compiles while the animation is still arriving.
  const [buffer] = await Promise.all([
    animation(files.animation),
    RuntimeLoader.awaitInstance(),
  ]);
  return new Promise((resolve, reject) => {
    const rive = new Rive({
      buffer,
      canvas,
      artboard: "GAIA",
      stateMachine: "Mascot",
      autoplay: true,
      autoBind: true,
      enableRiveAssetCDN: false,
      useOffscreenRenderer: files.sharesContext ?? false,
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
    grip: ({ size, turns, mood }) => {
      setNumber("heldSize", size);
      setNumber("heldTurn", turns);
      setText("heldMood", mood);
    },
    give: (picture) => {
      const hand = settings.image("held");
      if (picture && hand) hand.value = picture;
      setText("heldAs", picture ? "hold" : "");
    },
    carry: ({ isHeld, rush, tumble }) => {
      const carried = settings.boolean("carried");
      if (carried) carried.value = isHeld;
      setNumber("rush", rush);
      setNumber("tumble", tumble);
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
