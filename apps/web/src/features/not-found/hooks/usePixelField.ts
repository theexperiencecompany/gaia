import { useReducedMotion } from "motion/react";
import { type RefObject, useCallback, useEffect, useRef } from "react";
import { BALL, BOARD } from "@/features/not-found/config/stage";

const CELL = 22;
const FOUR = [
  "......####",
  ".....#####",
  "....######",
  "...###.###",
  "..###..###",
  ".###...###",
  "###....###",
  "##########",
  "##########",
  "##########",
  ".......###",
  ".......###",
  ".......###",
  ".......###",
];
const FOUR_X = [368, 1072];
/** Broken off the second 4, lying beside it: x, y and degrees. */
const FALLEN = [
  [1184, 541, 9],
  [1207, 541, -14],
  [1229, 543, 31],
  [1208, 516, 22],
  [1249, 518, 4],
  [1180, 520, -8],
  [1248, 542, -22],
];
const isBrokenOff = (row: number, column: number) =>
  (row >= 11 && column >= 8) || (row === 10 && column === 9);

const POINTER_REACH = 95;
const STIFFNESS = 34;
const DAMPING = 5.2;
/** However hard they are hit, they stay on the page. */
const TOP_SPEED = 1300;

interface Pixel {
  homeX: number;
  homeY: number;
  homeTurn: number;
  isLit: boolean;
  x: number;
  y: number;
  turn: number;
  vx: number;
  vy: number;
  spin: number;
}

function pixel(x: number, y: number, turn: number, isLit: boolean): Pixel {
  return {
    homeX: x,
    homeY: y,
    homeTurn: turn,
    isLit,
    x,
    y,
    turn,
    vx: 0,
    vy: 0,
    spin: 0,
  };
}

function allPixels(): Pixel[] {
  const standing = FOUR_X.flatMap((cx, four) =>
    FOUR.flatMap((cells, row) =>
      [...cells].flatMap((cell, column) =>
        cell === "#" && !(four === 1 && isBrokenOff(row, column))
          ? [
              pixel(
                cx + (column - 4.5) * CELL,
                BALL.y - 143 + row * CELL,
                0,
                false,
              ),
            ]
          : [],
      ),
    ),
  );
  return [
    ...standing,
    ...FALLEN.map(([x, y, degrees], i) =>
      pixel(x, y, (degrees * Math.PI) / 180, i % 3 === 0),
    ),
  ];
}

/** Knock pixels out of the way of something `reach` wide that moved by (dx, dy), in the board's units. */
function push(
  pixels: Pixel[],
  x: number,
  y: number,
  dx: number,
  dy: number,
  reach: number,
): boolean {
  const force = Math.min(60, Math.hypot(dx, dy));
  if (force < 1) return false;
  let hit = false;
  for (const p of pixels) {
    const ox = p.x - x;
    const oy = p.y - y;
    const far = Math.hypot(ox, oy) || 1;
    if (far > reach) continue;
    const near = 1 - far / reach;
    p.vx += ((ox / far) * force * 9 + dx * 5) * near;
    p.vy += ((oy / far) * force * 9 + dy * 5) * near;
    const speed = Math.hypot(p.vx, p.vy);
    if (speed > TOP_SPEED) {
      p.vx *= TOP_SPEED / speed;
      p.vy *= TOP_SPEED / speed;
    }
    p.spin += (Math.random() - 0.5) * force * 0.5 * near;
    hit = true;
  }
  return hit;
}

/** Move every pixel towards its place; whether any is still out of it. */
function settle(pixels: Pixel[], dt: number): boolean {
  const drag = Math.exp(-DAMPING * dt);
  let isLoose = false;
  for (const p of pixels) {
    p.vx = (p.vx + (p.homeX - p.x) * STIFFNESS * dt) * drag;
    p.vy = (p.vy + (p.homeY - p.y) * STIFFNESS * dt) * drag;
    p.spin = (p.spin + (p.homeTurn - p.turn) * STIFFNESS * dt) * drag;
    p.x += p.vx * dt;
    p.y += p.vy * dt;
    p.turn += p.spin * dt;
    const isHome =
      Math.abs(p.homeX - p.x) + Math.abs(p.homeY - p.y) < 0.3 &&
      Math.abs(p.vx) + Math.abs(p.vy) < 4;
    if (!isHome) {
      isLoose = true;
      continue;
    }
    p.x = p.homeX;
    p.y = p.homeY;
    p.turn = p.homeTurn;
    p.vx = 0;
    p.vy = 0;
    p.spin = 0;
  }
  return isLoose;
}

/** Draw the two 4s as pixels on a canvas over the page. Returns how to tell it where GAIA has been thrown. */
export function usePixelField(
  canvasRef: RefObject<HTMLCanvasElement | null>,
  scale: number,
  onStir: (isStirred: boolean) => void,
): (place: { x: number; y: number }) => void {
  const isCalm = useReducedMotion() ?? false;
  const pixelsRef = useRef<Pixel[] | null>(null);
  const bumpRef = useRef<((place: { x: number; y: number }) => void) | null>(
    null,
  );

  useEffect(() => {
    const canvas = canvasRef.current;
    const context = canvas?.getContext("2d");
    if (!canvas || !context) return;
    pixelsRef.current ??= allPixels();
    const pixels = pixelsRef.current;
    let frame = 0;
    let last = 0;
    let isStirred = false;
    let pointer: { x: number; y: number } | null = null;
    let ball = { x: BALL.x, y: BALL.y };

    const draw = () => {
      const { clientWidth: width, clientHeight: height } = canvas;
      const sharp = Math.min(2, window.devicePixelRatio || 1);
      if (canvas.width !== Math.round(width * sharp))
        canvas.width = Math.round(width * sharp);
      if (canvas.height !== Math.round(height * sharp))
        canvas.height = Math.round(height * sharp);
      const colours = getComputedStyle(canvas);
      const ink = colours.getPropertyValue("--ink");
      const lit = colours.getPropertyValue("--trail");
      context.setTransform(1, 0, 0, 1, 0, 0);
      context.clearRect(0, 0, canvas.width, canvas.height);
      const unit = scale * sharp;
      const left = canvas.width / 2 - (BOARD.width / 2) * unit;
      const top = canvas.height / 2 - (BOARD.height / 2) * unit;
      const half = (CELL - 2.4) / 2;
      for (const p of pixels) {
        const cos = Math.cos(p.turn) * unit;
        const sin = Math.sin(p.turn) * unit;
        context.setTransform(
          cos,
          sin,
          -sin,
          cos,
          left + p.x * unit,
          top + p.y * unit,
        );
        context.fillStyle = p.isLit ? lit : ink;
        context.beginPath();
        context.roundRect(-half, -half, half * 2, half * 2, 3);
        context.fill();
      }
    };
    const stir = (now: boolean) => {
      if (now === isStirred) return;
      isStirred = now;
      onStir(now);
    };
    const step = (now: number) => {
      const dt = Math.min(0.033, (now - last) / 1000 || 0.016);
      last = now;
      const isLoose = settle(pixels, dt);
      draw();
      stir(isLoose);
      frame = isLoose ? requestAnimationFrame(step) : 0;
    };
    const run = () => {
      if (frame) return;
      last = performance.now();
      frame = requestAnimationFrame(step);
    };
    const onPointer = (event: PointerEvent) => {
      const to = {
        x: (event.clientX - window.innerWidth / 2) / scale + BOARD.width / 2,
        y: (event.clientY - window.innerHeight / 2) / scale + BOARD.height / 2,
      };
      const from = pointer ?? to;
      pointer = to;
      if (push(pixels, to.x, to.y, to.x - from.x, to.y - from.y, POINTER_REACH))
        run();
    };
    bumpRef.current = ({ x, y }) => {
      const to = { x: BALL.x + x / scale, y: BALL.y + y / scale };
      const hit = push(
        pixels,
        to.x,
        to.y,
        to.x - ball.x,
        to.y - ball.y,
        BALL.size / 2 + 20,
      );
      ball = to;
      if (hit) run();
    };

    draw();
    if (pixels.some((p) => p.x !== p.homeX)) run();
    // The colours follow the theme, which can change while the page is open.
    const theme = new MutationObserver(draw);
    theme.observe(document.documentElement, { attributeFilter: ["class"] });
    window.addEventListener("resize", draw);
    if (!isCalm)
      window.addEventListener("pointermove", onPointer, { passive: true });
    return () => {
      cancelAnimationFrame(frame);
      theme.disconnect();
      window.removeEventListener("resize", draw);
      window.removeEventListener("pointermove", onPointer);
      bumpRef.current = null;
    };
  }, [canvasRef, scale, onStir, isCalm]);

  return useCallback((place) => bumpRef.current?.(place), []);
}
