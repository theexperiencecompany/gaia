import type { Call } from "@/stores/voiceModeStore";
import { FRAGMENT, RIPPLES, VERTEX } from "./lightShader";
import { callSound } from "./sound";

/** How often a new moment of the voice sets off outwards. */
const STEP_MS = 85;
/** The light follows the voice this much slower than the ear does: a syllable swells, it does not flash. */
const SWELL = 5.5;
const MOST_PIXELS = 2;

export interface LightState extends Pick<Call, "phase" | "isMuted"> {
  isDay: boolean;
}

function build(gl: WebGL2RenderingContext): WebGLProgram {
  const program = gl.createProgram();
  for (const [type, source] of [
    [gl.VERTEX_SHADER, VERTEX],
    [gl.FRAGMENT_SHADER, FRAGMENT],
  ] as const) {
    const shader = gl.createShader(type);
    if (!shader) throw new Error("The light could not make a shader");
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS))
      throw new Error(`The light: ${gl.getShaderInfoLog(shader)}`);
    gl.attachShader(program, shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS))
    throw new Error(`The light: ${gl.getProgramInfoLog(program)}`);
  return program;
}

/** The accent as three numbers, whatever way the theme writes it: the fill, as accent text is darker by day. */
function accentOf(element: HTMLElement): [number, number, number] {
  const pen = document.createElement("canvas").getContext("2d");
  if (!pen) return [0, 0, 0];
  pen.fillStyle = getComputedStyle(element).fill;
  pen.fillRect(0, 0, 1, 1);
  const [red, green, blue] = pen.getImageData(0, 0, 1, 1).data;
  return [red / 255, green / 255, blue / 255];
}

/** Keep the drawing in step with the canvas's size on the page; how many pixels one of the page's takes. */
function matchSize(
  canvas: HTMLCanvasElement,
  gl: WebGL2RenderingContext,
): number {
  const scale = Math.min(devicePixelRatio, MOST_PIXELS);
  const width = Math.round(canvas.clientWidth * scale);
  const height = Math.round(canvas.clientHeight * scale);
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
    gl.viewport(0, 0, width, height);
  }
  return scale;
}

/** Draw the light until told to stop. */
export function drawLight(
  canvas: HTMLCanvasElement,
  gl: WebGL2RenderingContext,
  read: () => LightState,
): () => void {
  const program = build(gl);
  const activate = gl.useProgram.bind(gl);
  activate(program);
  const set = (name: string, ...values: number[]) => {
    const place = gl.getUniformLocation(program, name);
    if (values.length === 1) gl.uniform1f(place, values[0]);
    else if (values.length === 2) gl.uniform2f(place, values[0], values[1]);
    else gl.uniform3f(place, values[0], values[1], values[2]);
  };
  const pastPlace = gl.getUniformLocation(program, "uPast");
  const past = new Float32Array(RIPPLES);
  const now = { uOpen: 0, uLit: 0, uWork: 0, uGaia: 0 };
  let steppedAt = performance.now();
  let before = steppedAt;
  let level = 0;
  let frame = 0;

  const settle = (seconds: number, { phase, isMuted }: LightState) => {
    const isOn = phase !== "off";
    const goals: Record<keyof typeof now, [goal: number, speed: number]> = {
      uOpen: [isOn ? 1 : 0, isOn ? 3.4 : 8],
      uLit: [isMuted || phase === "connecting" ? 0.3 : 1, 4],
      uWork: [phase === "working" ? 1 : 0, 3],
      uGaia: [phase === "gaia" || phase === "working" ? 1 : 0, 4],
    };
    for (const [name, [goal, speed]] of Object.entries(goals)) {
      const key = name as keyof typeof now;
      now[key] += (goal - now[key]) * (1 - Math.exp(-seconds * speed));
      set(key, now[key]);
    }
  };

  const draw = (time: number) => {
    frame = requestAnimationFrame(draw);
    const state = read();
    const seconds = Math.min(0.05, (time - before) / 1000);
    settle(seconds, state);
    const heard = Math.max(callSound.you, callSound.gaia);
    level += (heard - level) * (1 - Math.exp(-seconds * SWELL));
    before = time;
    while (time - steppedAt > STEP_MS) {
      steppedAt += STEP_MS;
      past.copyWithin(1, 0);
      past[0] = level;
    }
    // The newest one is still growing.
    past[0] = level;
    const scale = matchSize(canvas, gl);
    set("uScale", scale);
    set("uSize", canvas.clientWidth, canvas.clientHeight);
    set("uTime", (time / 1000) % 3600);
    set("uDay", state.isDay ? 1 : 0);
    set("uShift", (time - steppedAt) / STEP_MS);
    set("uTones", ...callSound.tones);
    gl.uniform1fv(pastPlace, past);
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  };
  set("uAccent", ...accentOf(canvas));
  frame = requestAnimationFrame(draw);
  return () => cancelAnimationFrame(frame);
}
