import {
  type CSSProperties,
  type ReactNode,
  type Ref,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import {
  clamp01,
  easeOut,
  lerp,
} from "@/features/landing/components/phone/motion";

interface ArrivingProps {
  enterFrames: number;
  from: "me" | "them";
  /** The share of the row it may fill. */
  maxWidth: string;
  children: ReactNode;
}

/** A row that inflates from its tail's corner as it arrives. */
export function Arriving({
  enterFrames,
  from,
  maxWidth,
  children,
}: Readonly<ArrivingProps>) {
  const share = easeOut(enterFrames, 14);
  return (
    <div
      style={{
        display: "flex",
        width: "100%",
        justifyContent: from === "me" ? "flex-end" : "flex-start",
      }}
    >
      <div
        style={{
          maxWidth,
          transform: `scale(${0.5 + 0.5 * share})`,
          transformOrigin: from === "me" ? "bottom right" : "bottom left",
          opacity: Math.min(1, share * 2.2),
        }}
      >
        {children}
      </div>
    </div>
  );
}

const TAIL_MINE =
  "M 0 0 L 0 2 A 16 16 0 0 0 16 18 L 20 18 L 20 17.54 A 10 10 0 0 1 13 8 L 13 0 Z";
const TAIL_THEIRS =
  "M 20 0 L 20 2 A 16 16 0 0 1 4 18 L 0 18 L 0 17.54 A 10 10 0 0 0 7 8 L 7 0 Z";

/** The bubble's own corner running out into a point, tucked under it so no seam shows. */
function Tail({
  isMine,
  color,
  scale,
}: Readonly<{ isMine: boolean; color: string; scale: number }>) {
  return (
    <svg
      viewBox="0 0 20 18"
      aria-hidden
      style={{
        position: "absolute",
        bottom: 0,
        [isMine ? "right" : "left"]: -7 * scale,
        width: 20 * scale,
        height: 18 * scale,
      }}
    >
      <path d={isMine ? TAIL_MINE : TAIL_THEIRS} fill={color} />
    </svg>
  );
}

interface BubbleLook {
  isMine: boolean;
  background: string;
  color: string;
  radius: number;
  padding: string;
  fontSize: number;
  lineHeight: number;
  /** How big its tail is drawn. */
  tailScale: number;
}

interface BubbleProps {
  look: BubbleLook;
  hasTail: boolean;
  children: ReactNode;
  /** The time and ticks, on the last line of text. */
  meta?: { node: ReactNode; width: number; right: number; bottom: number };
}

function Bubble({ look, hasTail, children, meta }: Readonly<BubbleProps>) {
  const { isMine, background, color, radius, padding, fontSize, lineHeight } =
    look;
  return (
    <div style={{ position: "relative" }}>
      {/* Under the bubble, so it never covers a letter. */}
      {hasTail && (
        <Tail isMine={isMine} color={background} scale={look.tailScale} />
      )}
      <div
        style={{
          position: "relative",
          color,
          background,
          padding,
          borderRadius: radius,
          fontSize,
          lineHeight: `${lineHeight}px`,
          letterSpacing: "-0.01em",
          wordBreak: "break-word",
          whiteSpace: "pre-wrap",
        }}
      >
        {children}
        {meta && (
          <>
            {/* Keeps room for the time on the last line, so it never needs a line of its own. */}
            <span
              aria-hidden
              style={{
                display: "inline-block",
                width: meta.width,
                height: 1,
                verticalAlign: "baseline",
              }}
            />
            <span
              style={{
                position: "absolute",
                right: meta.right,
                bottom: meta.bottom,
                display: "inline-flex",
              }}
            >
              {meta.node}
            </span>
          </>
        )}
      </div>
    </div>
  );
}

/** Three dots hopping one after another. */
function HoppingDots({
  color,
  size,
  frame,
}: Readonly<{ color: string; size: number; frame: number }>) {
  const period = 42;
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: size * 0.62,
        height: size * 2.2,
      }}
    >
      {[0, 1, 2].map((dot) => {
        const phase = ((frame - dot * 7 + period) % period) / period;
        const lift = Math.max(0, Math.sin(phase * Math.PI * 2)) * size * 0.8;
        return (
          <span
            key={dot}
            style={{
              width: size,
              height: size,
              borderRadius: 9999,
              background: color,
              transform: `translateY(${-lift}px)`,
              opacity: 0.85,
            }}
          />
        );
      })}
    </span>
  );
}

/** Three dots breathing in place. */
export function BreathingDots({
  color,
  frame,
}: Readonly<{ color: string; frame: number }>) {
  const period = 84;
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        verticalAlign: "middle",
        gap: 4,
      }}
    >
      {[0, 1, 2].map((dot) => {
        const phase =
          ((frame - dot * period * 0.16 + period) % period) / period;
        const swell = Math.max(0, Math.sin(phase * Math.PI));
        return (
          <span
            key={dot}
            style={{
              width: 6,
              height: 6,
              borderRadius: 9999,
              background: color,
              opacity: 0.45 + swell * 0.55,
              transform: `scale(${0.74 + swell * 0.26})`,
            }}
          />
        );
      })}
    </span>
  );
}

interface Size {
  w: number;
  h: number;
}

/** The size a node was last laid out at, whatever it is scaled to. */
function useSize(): [Ref<HTMLDivElement>, Size | null] {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<Size | null>(null);
  // Every render: what is inside changes with the message, not with a dependency.
  useLayoutEffect(() => {
    const node = ref.current;
    if (!node || node.offsetHeight === 0) return;
    const { offsetWidth: w, offsetHeight: h } = node;
    if (size?.w !== w || size.h !== h) setSize({ w, h });
  });
  return [ref, size];
}

interface TalkingBubbleProps extends BubbleProps {
  isTyping: boolean;
  revealFrames?: number;
  dots: { color: string; size: number };
  frame: number;
}

/** A bubble whose dots grow into the text in one move: it never leaves and comes back. */
export function TalkingBubble({
  isTyping,
  revealFrames,
  dots,
  frame,
  look,
  hasTail,
  meta,
  children,
}: Readonly<TalkingBubbleProps>) {
  const [textRef, textSize] = useSize();
  const [dotsRef, dotsSize] = useSize();
  const side = look.isMine ? "right" : "left";
  const dotsBubble = (
    <Bubble look={look} hasTail={false}>
      <HoppingDots {...dots} frame={frame} />
    </Bubble>
  );
  const textBubble = (
    <Bubble look={look} hasTail={hasTail} meta={meta}>
      {children}
    </Bubble>
  );
  const row: CSSProperties = {
    position: "relative",
    display: "flex",
    flexDirection: "column",
    justifyContent: "flex-end",
    alignItems: look.isMine ? "flex-end" : "flex-start",
  };

  if (isTyping)
    return (
      <div ref={dotsRef} style={{ display: "inline-block" }}>
        {dotsBubble}
      </div>
    );
  if (revealFrames === undefined) return textBubble;
  // Its first frame: the text is laid out unseen, to learn how far to grow.
  if (textSize === null || dotsSize === null)
    return (
      <div style={row}>
        <div ref={dotsRef}>{dotsBubble}</div>
        <div ref={textRef} style={{ opacity: 0 }}>
          {textBubble}
        </div>
      </div>
    );

  const share = easeOut(revealFrames, 9);
  const dotsOpacity = clamp01(1 - share / 0.4);
  return (
    <div style={{ ...row, height: lerp(dotsSize.h, textSize.h, share) }}>
      {dotsOpacity > 0.01 && (
        <div
          style={{
            position: "absolute",
            bottom: 0,
            [side]: 0,
            opacity: dotsOpacity,
          }}
        >
          {dotsBubble}
        </div>
      )}
      <div
        ref={textRef}
        style={{
          transform: `scale(${lerp(0.86, 1, share)})`,
          transformOrigin: `bottom ${side}`,
          opacity: clamp01((share - 0.1) / 0.45),
        }}
      >
        {textBubble}
      </div>
    </div>
  );
}
