/** GAIA's animated file on a canvas: in its everyday look until it is dressed. */

import type { Rive } from "@rive-app/webgl2";
import { colourSettings } from "../mascot/colourSettings";
import type { MascotFiles, MascotHandle } from "./mascot.types";

/** How GAIA Cloud labels an animation it sends unpacked, the browser having undone a tighter packing. */
const UNPACKED_TYPE = "application/x-rive";

/** The page's own download of a file, once; nothing when it started none, or lost it on the way. */
async function pageDownload(url: string): Promise<Blob | undefined> {
  const files = window.gaiaFiles;
  if (!files) return undefined;
  const address = new URL(url, window.location.href).href;
  const download = files[address];
  delete files[address];
  try {
    const file = await download;
    return file?.ok ? await file.blob() : undefined;
  } catch {
    // The caller asks for it again, and reports it if that fails too.
    return undefined;
  }
}

/** Loads each file once for every GAIA on the page; one that failed is asked for again. */
function oncePerFile<T>() {
  const loads = new Map<string, Promise<T>>();
  return (url: string, load: (url: string) => Promise<T>): Promise<T> => {
    const known = loads.get(url);
    if (known) return known;
    const file = load(url);
    loads.set(url, file);
    file.catch(() => loads.delete(url));
    return file;
  };
}

const animations = oncePerFile<ArrayBuffer>();
const players = oncePerFile<void>();

async function fetchAnimation(url: string): Promise<Blob> {
  const file = await fetch(url);
  if (!file.ok)
    throw new Error(`GAIA's animation did not load: ${file.status}`);
  return file.blob();
}

async function unpack(url: string): Promise<ArrayBuffer> {
  const file = (await pageDownload(url)) ?? (await fetchAnimation(url));
  if (file.type === UNPACKED_TYPE) return file.arrayBuffer();
  const unpacked = file.stream().pipeThrough(new DecompressionStream("gzip"));
  return new Response(unpacked).arrayBuffer();
}

/** The player takes only an address for its wasm, so the page's download is given a local one while it loads. */
async function startPlayer(
  { RuntimeLoader }: MascotFiles["player"]["code"],
  url: string,
): Promise<void> {
  const file = await pageDownload(url);
  RuntimeLoader.setWasmFallbackUrl(null);
  if (!file) {
    RuntimeLoader.setWasmUrl(url);
    await RuntimeLoader.awaitInstance();
    return;
  }
  const address = URL.createObjectURL(file);
  try {
    RuntimeLoader.setWasmUrl(address);
    await RuntimeLoader.awaitInstance();
  } finally {
    URL.revokeObjectURL(address);
  }
}

async function open(
  canvas: HTMLCanvasElement,
  files: MascotFiles,
): Promise<Rive> {
  const { code, wasm } = files.player;
  const { Alignment, Fit, Layout, Rive } = code;
  // Together: the player compiles while the animation is still arriving.
  const [buffer] = await Promise.all([
    animations(files.animation, unpack),
    players(wasm, (url) => startPlayer(code, url)),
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
    tellTime: (hour) => setNumber("hour", hour),
    onFeeling: (listener) => {
      const feeling = settings.string("feeling");
      feeling?.on(() => listener(feeling.value));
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
