/** GAIA's animated file on a canvas, in its everyday look. */

import { Alignment, Fit, Layout, Rive, RuntimeLoader } from "@rive-app/webgl2";
import wasmUrl from "@rive-app/webgl2/rive.wasm?url";
import fileUrl from "./assets/gaia.riv?url";

RuntimeLoader.setWasmUrl(wasmUrl);
RuntimeLoader.setWasmFallbackUrl(null);

/** What GAIA acts out and how it feels, by the animated file's own names. */
export interface Activity {
  state: "idle" | "email" | "scheduling" | "checklist" | "creating" | "places";
  mood?: "neutral" | "shut" | "beam" | "surprised" | "squint" | "content";
  /** The date a calendar lands on. */
  date?: { day: number; month: string };
}

export interface Mascot {
  act: (activity: Activity) => void;
  /** Where to look, each way from -1 to 1. */
  lookTowards: (x: number, y: number) => void;
  touch: (
    type: "mousedown" | "mouseup",
    at: { clientX: number; clientY: number },
  ) => void;
  /** Match the drawing to the canvas's size on the page. */
  resize: () => void;
}

function open(canvas: HTMLCanvasElement): Promise<Rive> {
  return new Promise((resolve, reject) => {
    const rive = new Rive({
      src: fileUrl,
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

export async function wakeMascot(canvas: HTMLCanvasElement): Promise<Mascot> {
  const rive = await open(canvas);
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
  };
}
