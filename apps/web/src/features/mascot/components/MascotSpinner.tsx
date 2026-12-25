import { type CSSProperties, useId } from "react";
import {
  EYE_GLOW,
  EYES,
  LINE_COLOURS,
  SHAPES,
  VISOR,
} from "@/features/mascot/config/drawing";
import { cn } from "@/lib/utils";
import styles from "./MascotSpinner.module.css";

/** The ball's radius is 200; the rest is air for its line. */
const HALF = 204;
const VIEW = `${-HALF} ${-HALF} ${HALF * 2} ${HALF * 2}`;
/** The line's weight in pixels, a hair finer where there is little room. */
const LINE_WIDTH = { page: 1.5, inline: 1.25 } as const;

/** The ball's line starts at the lower left. */
const BALL_LINE =
  "M-141.4 141.4A200 200 0 0 1 141.4-141.4A200 200 0 0 1-141.4 141.4";
/** The visor's goes the other way, from the lower right. */
const VISOR_LINE =
  "M150 90C180 38 172-52 132-78 92-100 52-44 16-44-20-44-72-106-112-80-152-46-156 46-120 96-90 134-32 142 18 142 72 142 122 130 150 90";
/** An eye, the cheek that covers its lower part and the line round it when it is happy, and that cheek's visible edge. The pen goes up over the eye and back along the edge. */
const EYE_LINES = {
  left: {
    eye: "M0 70A44.9 70 0 0 1 0-70A44.9 70 0 0 1 0 70",
    cheek: "M-46 18A46 54 0 0 1 46 18H70V160H-70V18Z",
    smile: "M46 18A46 54 0 0 0-46 18",
  },
  right: {
    eye: "M0 65A41.7 65 0 0 0 0-65A41.7 65 0 0 0 0 65",
    cheek: "M-42.8 17A42.8 50 0 0 1 42.8 17H70V160H-70V17Z",
    smile: "M-42.8 17A42.8 50 0 0 1 42.8 17",
  },
} as const;
const CHEEK_LINE = {
  left: styles.leftCheek,
  right: styles.rightCheek,
} as const;
/** The top of the rising colours: waves 260 long, far enough across to drift along. */
const LEVEL =
  "M-520-240q65-26 130 0t130 0 130 0 130 0 130 0 130 0 130 0 130 0 130 0 130 0V800H-520Z";

const placeOf = ({ x, y, tilt }: (typeof EYES)[number]) =>
  `translate(${x} ${y}) rotate(${tilt})`;

function Shapes({ group }: Readonly<{ group: "helmet" | "visor" }>) {
  return SHAPES.filter((shape) => shape.group === group).map((shape) => (
    <path
      key={shape.id}
      d={shape.d}
      fill={shape.fill}
      transform={shape.transform}
    />
  ));
}

/** Its width in pixels where a whole page waits, and in a list or a narrow column. */
const SIZES = { page: 72, inline: 36 } as const;

interface MascotSpinnerProps {
  size?: keyof typeof SIZES;
  /** What is loading, for a screen reader. */
  label?: string;
}

/** Four thin lines draw GAIA, its colours rise inside them, and it jumps for joy. */
export function MascotSpinner({
  size = "page",
  label = "Loading",
}: Readonly<MascotSpinnerProps>) {
  const width = SIZES[size];
  const id = useId();
  const by = (clip: string) => `url(#${id}-${clip})`;
  return (
    <svg
      viewBox={VIEW}
      width={width}
      height={width}
      role="img"
      aria-label={label}
      data-slot="spinner"
      className={cn(styles.spinner, styles.body)}
      style={
        {
          "--line": LINE_COLOURS.line,
          "--eye-line": LINE_COLOURS.eyeLine,
          "--glow": LINE_COLOURS.glow,
          "--blur": `${(HALF * 2) / 36}px`,
        } as CSSProperties
      }
    >
      <defs>
        <clipPath id={`${id}-ball`}>
          <circle r="200" />
        </clipPath>
        <clipPath id={`${id}-visor`}>
          <path d={VISOR} />
        </clipPath>
        <clipPath id={`${id}-level`}>
          <path d={LEVEL} className={styles.level} />
        </clipPath>
        {EYES.map((eye) => (
          <g key={eye.id}>
            <clipPath id={`${id}-${eye.id}`}>
              <path d={EYE_LINES[eye.id].eye} />
            </clipPath>
            <clipPath id={`${id}-${eye.id}-above-cheek`}>
              <path
                d={`M-400-600H400V400H-400Z${EYE_LINES[eye.id].cheek}`}
                clipRule="evenodd"
                className={styles.cheek}
              />
            </clipPath>
          </g>
        ))}
        <radialGradient id={`${id}-glow`}>
          <stop offset=".45" stopColor={EYE_GLOW} stopOpacity=".5" />
          <stop offset="1" stopColor={EYE_GLOW} stopOpacity="0" />
        </radialGradient>
      </defs>

      <g className={styles.colours}>
        <g clipPath={by("level")}>
          <g clipPath={by("ball")}>
            <Shapes group="helmet" />
            <g clipPath={by("visor")}>
              <Shapes group="visor" />
              <g className={styles.gaze}>
                {EYES.map((eye) => {
                  const [rim, light, glint] = eye.shapes;
                  return (
                    <g key={eye.id} transform={placeOf(eye)}>
                      <ellipse
                        rx="76"
                        ry="104"
                        fill={by("glow")}
                        className={styles.awake}
                      />
                      <g clipPath={by(`${eye.id}-above-cheek`)}>
                        <path d={rim.d} fill={rim.fill} />
                        <path d={light.d} fill={light.fill} />
                        <path
                          d={glint.d}
                          fill={glint.fill}
                          className={styles.awake}
                        />
                      </g>
                      <g clipPath={by(eye.id)}>
                        <path
                          d={EYE_LINES[eye.id].smile}
                          fill="none"
                          stroke={rim.fill}
                          strokeWidth="9"
                          className={styles.cheek}
                        />
                      </g>
                    </g>
                  );
                })}
              </g>
            </g>
          </g>
        </g>
      </g>

      <g
        className={styles.lines}
        strokeWidth={(LINE_WIDTH[size] * HALF * 2) / width}
      >
        <path
          d={BALL_LINE}
          pathLength={1}
          className={cn(styles.line, styles.ball)}
        />
        <path
          d={VISOR_LINE}
          pathLength={1}
          className={cn(styles.line, styles.visor)}
        />
        <g className={cn(styles.gaze, styles.eyeLines)}>
          {EYES.map((eye) => (
            <g key={eye.id} transform={placeOf(eye)}>
              <g clipPath={by(`${eye.id}-above-cheek`)}>
                <path
                  d={EYE_LINES[eye.id].eye}
                  pathLength={1}
                  className={cn(styles.line, styles[eye.id])}
                />
              </g>
              <g clipPath={by(eye.id)}>
                <g className={styles.cheek}>
                  <path
                    d={EYE_LINES[eye.id].smile}
                    pathLength={1}
                    className={cn(styles.line, CHEEK_LINE[eye.id])}
                  />
                </g>
              </g>
            </g>
          ))}
        </g>
      </g>
    </svg>
  );
}
