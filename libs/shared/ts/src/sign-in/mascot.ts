/** GAIA's animated file on a canvas, in its everyday look. */

import type { Rive } from "@rive-app/webgl2";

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

/** What GAIA acts out and how it feels, by the animated file's own names. */
export interface Activity {
  state: "idle" | "email" | "scheduling" | "checklist" | "creating" | "places";
  mood?: "neutral" | "shut" | "beam" | "surprised" | "squint" | "content";
  /** The date a calendar lands on. */
  date?: { day: number; month: string };
}

export interface MascotHandle {
  act: (activity: Activity) => void;
  /** Where to look, each way from -1 to 1. */
  lookTowards: (x: number, y: number) => void;
  touch: (
    type: "mousedown" | "mouseup",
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

  return {
    act: ({ state, mood, date }) => {
      setNumber("day", date?.day ?? 0);
      setText("month", date?.month ?? "");
      const setting = settings.enum("state");
      if (setting) setting.value = state;
      setText("mood", mood ?? "");
    },
    lookTowards: (x, y) => {
      setNumber("lookX", x);
      setNumber("lookY", y);
    },
    touch: (type, at) => {
      canvas.dispatchEvent(new MouseEvent(type, at));
    },
    resize: () => rive.resizeDrawingSurfaceToCanvas(),
    sleep: () => rive.cleanup(),
  };
}
