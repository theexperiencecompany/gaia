import {
  BlurStyle,
  createPicture,
  PaintStyle,
  type SkCanvas,
  Skia,
  type SkPaint,
  type SkPicture,
  type SkRuntimeEffect,
  StrokeCap,
  StrokeJoin,
  TileMode,
} from "@shopify/react-native-skia";
import { EDGE_RADIUS, type Layout } from "./layout";
import { boxOf, dipWidth, EDGE_WIDTH, type World } from "./opening";
import { PANE } from "./pane";
import { type Point, WORD_SIZE } from "./shapes";

interface Coat {
  paint: SkPaint;
  /** Against the line's own width. */
  wide: number;
  alpha: number;
}

/** What the picture is drawn with, made once. */
export interface Brushes {
  pane: SkRuntimeEffect;
  room: SkPaint;
  /** The page the room turns into when GAIA lands, as red, green and blue; null leaves it night. */
  page: readonly number[] | null;
  coats: Coat[];
  spark: SkPaint;
}

const GLINT = { sparks: 26, apart: 0.0042, roundsPerSecond: 0.42 };
const SPARK_PT = 54;
const NIGHT = [0, 0, 0];

function pen(): SkPaint {
  const paint = Skia.Paint();
  paint.setAntiAlias(true);
  paint.setStyle(PaintStyle.Stroke);
  paint.setStrokeCap(StrokeCap.Round);
  paint.setStrokeJoin(StrokeJoin.Round);
  return paint;
}

function glow(sigma: number): SkPaint {
  const paint = pen();
  paint.setColor(Skia.Color("#1a9be6"));
  paint.setMaskFilter(Skia.MaskFilter.MakeBlur(BlurStyle.Normal, sigma, true));
  return paint;
}

function plain(colour: string): SkPaint {
  const paint = pen();
  paint.setColor(Skia.Color(colour));
  return paint;
}

export function makeBrushes(
  { left, top, scale }: Layout["word"],
  page: string | null = null,
): Brushes {
  const pane = Skia.RuntimeEffect.Make(PANE);
  if (!pane) throw new Error("The window's glass did not compile");
  const ink = pen();
  ink.setShader(
    Skia.Shader.MakeLinearGradient(
      { x: left, y: top },
      { x: left + WORD_SIZE.width * scale, y: top + WORD_SIZE.height * scale },
      ["#ffffff", "#c4f4ff", "#29b6ff"].map((c) => Skia.Color(c)),
      null,
      TileMode.Clamp,
    ),
  );
  const spark = Skia.Paint();
  spark.setAntiAlias(true);
  spark.setShader(
    Skia.Shader.MakeRadialGradient(
      { x: 0, y: 0 },
      1,
      ["#ffffff", "#eafbff", "#7fe2ffaa", "#1583c740", "#1583c700"].map((c) =>
        Skia.Color(c),
      ),
      [0, 0.09, 0.17, 0.5, 1],
      TileMode.Clamp,
    ),
  );
  return {
    pane,
    room: Skia.Paint(),
    page: page === null ? null : Array.from(Skia.Color(page)).slice(0, 3),
    coats: [
      { paint: glow(17), wide: 1.15, alpha: 0.5 },
      { paint: plain("#1583c7"), wide: 1.15, alpha: 0.5 },
      { paint: glow(6), wide: 1.05, alpha: 0.55 },
      { paint: plain("#29b6ff"), wide: 1.05, alpha: 0.55 },
      { paint: ink, wide: 1, alpha: 1 },
    ],
    spark,
  };
}

function drawRoom(canvas: SkCanvas, world: World, brushes: Brushes): void {
  "worklet";
  const { t, layout, look, gaia, lamp, sag } = world;
  const { word } = layout;
  const { x, y, w, h } = boxOf(world);
  const clamp = (v: number) => Math.min(1, Math.max(0, v));
  const comesUp = clamp(t / 0.8);
  const early = t < 0.8 ? comesUp * comesUp * (3 - 2 * comesUp) * 0.7 : 1;
  const shader = brushes.pane.makeShader([
    layout.width,
    layout.height,
    t,
    clamp(look.night.now),
    clamp(look.fill.now),
    EDGE_RADIUS,
    Math.max(0, look.glow.now),
    sag.now,
    dipWidth(layout),
    x + w / 2,
    y + h / 2,
    w / 2,
    h / 2,
    gaia.x.now,
    gaia.y.now,
    gaia.d.now / 2,
    lamp.x,
    lamp.y,
    clamp(look.lamp.now) * early,
    world.rim,
    EDGE_WIDTH,
    word.left,
    word.top,
    WORD_SIZE.width * word.scale,
    WORD_SIZE.height * word.scale,
    world.tilt.x.now,
    world.tilt.y.now,
    brushes.page ? clamp(look.fill.now) : 0,
    ...(brushes.page ?? NIGHT),
  ]);
  brushes.room.setShader(shader);
  canvas.drawPaint(brushes.room);
  shader.dispose();
}

function drawSpark(
  canvas: SkCanvas,
  { spark }: Brushes,
  at: Point,
  alpha: number,
  size: number,
): void {
  "worklet";
  if (alpha <= 0.01) return;
  canvas.save();
  canvas.translate(at.x, at.y);
  canvas.scale(size, size);
  spark.setAlphaf(Math.min(1, alpha));
  canvas.drawCircle(0, 0, 1, spark);
  canvas.restore();
}

function drawLine(canvas: SkCanvas, { line }: World, brushes: Brushes): void {
  "worklet";
  const { points, width, alpha } = line;
  if (points.length < 2 || alpha <= 0.004) return;
  const builder = Skia.PathBuilder.Make();
  builder.moveTo(points[0].x, points[0].y);
  for (let i = 1; i < points.length - 1; i++) {
    const [p, next] = [points[i], points[i + 1]];
    builder.quadTo(p.x, p.y, (p.x + next.x) / 2, (p.y + next.y) / 2);
  }
  const last = points[points.length - 1];
  builder.lineTo(last.x, last.y);
  const path = builder.build();
  for (const { paint, wide, alpha: strength } of brushes.coats) {
    paint.setStrokeWidth(width * wide);
    paint.setAlphaf(alpha * strength);
    canvas.drawPath(path, paint);
  }
  path.dispose();
  builder.dispose();
}

function drawGlint(canvas: SkCanvas, world: World, brushes: Brushes): void {
  "worklet";
  const strength = world.look.glint.now;
  const { points } = world.line;
  if (strength <= 0.01 || points.length < 2) return;
  const head = world.t * GLINT.roundsPerSecond;
  for (let i = 0; i < GLINT.sparks; i++) {
    const round = (((head - i * GLINT.apart) % 1) + 1) % 1;
    const fade = (1 - i / GLINT.sparks) ** 2 * (i ? 0.3 : 1);
    const at = points[Math.floor(round * (points.length - 1))];
    drawSpark(canvas, brushes, at, strength * fade, i ? 20 : 40);
  }
}

/** The room, the glass and the line, as they are now. */
export function paint(world: World, brushes: Brushes): SkPicture {
  "worklet";
  return createPicture(
    (canvas) => {
      "worklet";
      drawRoom(canvas, world, brushes);
      drawLine(canvas, world, brushes);
      drawSpark(canvas, brushes, world.spark, world.spark.alpha, SPARK_PT);
      drawGlint(canvas, world, brushes);
    },
    { width: world.layout.width, height: world.layout.height },
  );
}
