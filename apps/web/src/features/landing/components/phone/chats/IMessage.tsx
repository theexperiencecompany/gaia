import {
  type CSSProperties,
  type ReactNode,
  useLayoutEffect,
  useRef,
  useState,
} from "react";
import { ContactPhoto } from "@/features/landing/components/phone/ContactPhoto";
import { CLOCK, CONTACT } from "@/features/landing/components/phone/messages";
import type {
  ChatScreenProps,
  TimedMessage,
} from "@/features/landing/components/phone/messages.types";
import { clamp01, settle } from "@/features/landing/components/phone/motion";
import {
  SAFE_BOTTOM,
  SYSTEM_FONT,
} from "@/features/landing/components/phone/Phone";

const BLUE = "#0088FF";
const GREY = "#E9E9EB";
const META = "#8E8E93";
const ICON = "#404040";
const PLACEHOLDER = "#CCCCCC";
/** A Liquid Glass control on a white thread: a sheen, a hairline edge and a soft shadow. */
const GLASS: CSSProperties = {
  background:
    "linear-gradient(180deg, rgba(255,255,255,0.7) 0%, rgba(255,255,255,0) 55%), linear-gradient(180deg, rgba(252,252,254,0.94) 0%, rgba(241,242,246,0.94) 100%)",
  boxShadow:
    "0 0 0 0.5px rgba(0,0,0,0.1), inset 0 1px 0.5px rgba(255,255,255,0.95), inset 0 -1px 1px rgba(255,255,255,0.7), 0 1px 2px rgba(0,0,0,0.07), 0 6px 22px rgba(0,0,0,0.09)",
};
const HEADER_HEIGHT = 150;
const CONTROL = 45;
const DOTS_HEIGHT = 38;
const PAD_LEFT = 28;
const PAD_RIGHT = 24;
const GAP_SAME = 3;
const GAP_OTHER = 17;
const RECEIPT_HEIGHT = 24;
/** How far a tail hangs below its bubble. */
const TAIL_DROP = 6;
const WAVE = [4.6, 9.2, 17.6, 9.2, 4.6];

const BACK_CHEVRON =
  "M288.793 339.007C288.793 338.841 288.821 338.691 288.876 338.559C288.937 338.426 289.031 338.299 289.158 338.177L297.567 330.05C297.772 329.846 298.023 329.743 298.322 329.743C298.521 329.743 298.701 329.793 298.862 329.893C299.028 329.987 299.158 330.114 299.252 330.274C299.352 330.435 299.401 330.615 299.401 330.814C299.401 331.107 299.293 331.365 299.078 331.586L291.375 339.007L299.078 346.419C299.293 346.641 299.401 346.898 299.401 347.191C299.401 347.396 299.352 347.579 299.252 347.739C299.158 347.905 299.028 348.035 298.862 348.129C298.701 348.223 298.521 348.271 298.322 348.271C298.023 348.271 297.772 348.168 297.567 347.963L289.158 339.837C289.031 339.715 288.937 339.588 288.876 339.455C288.821 339.317 288.793 339.167 288.793 339.007Z";
const NAME_CHEVRON =
  "M470.945 386.475C470.945 386.377 470.929 386.289 470.896 386.211C470.861 386.133 470.805 386.058 470.73 385.986L465.784 381.206C465.664 381.086 465.516 381.025 465.34 381.025C465.223 381.025 465.117 381.055 465.022 381.113C464.925 381.169 464.848 381.243 464.793 381.338C464.734 381.432 464.705 381.538 464.705 381.655C464.705 381.828 464.769 381.979 464.896 382.109L469.427 386.475L464.896 390.835C464.769 390.965 464.705 391.117 464.705 391.289C464.705 391.41 464.734 391.517 464.793 391.611C464.848 391.709 464.925 391.785 465.022 391.841C465.117 391.896 465.223 391.924 465.34 391.924C465.516 391.924 465.664 391.864 465.784 391.743L470.73 386.963C470.805 386.891 470.861 386.816 470.896 386.738C470.929 386.657 470.945 386.569 470.945 386.475Z";
const PLUS =
  "M289.238 684.949C289.238 684.604 289.362 684.308 289.609 684.061C289.857 683.813 290.153 683.689 290.498 683.689H296.25V677.947C296.25 677.602 296.37 677.306 296.611 677.059C296.852 676.811 297.148 676.688 297.5 676.688C297.845 676.688 298.141 676.811 298.389 677.059C298.636 677.306 298.76 677.602 298.76 677.947V683.689H304.512C304.85 683.689 305.143 683.813 305.391 684.061C305.638 684.308 305.762 684.604 305.762 684.949C305.762 685.301 305.638 685.6 305.391 685.848C305.143 686.089 304.85 686.209 304.512 686.209H298.76V691.961C298.76 692.299 298.636 692.592 298.389 692.84C298.141 693.087 297.845 693.211 297.5 693.211C297.148 693.211 296.852 693.087 296.611 692.84C296.37 692.592 296.25 692.299 296.25 691.961V686.209H290.498C290.153 686.209 289.857 686.089 289.609 685.848C289.362 685.6 289.238 685.301 289.238 684.949Z";
const DROPLET_SENT =
  "M-19.163 0C-19.104 0-19.053.04-19.006.076C-13.716 4.147-11.001 6.107-7.519 5.993C-7.352 5.988-7.274 5.79-7.385 5.666C-9.634 3.156-10.376 1.884-10.157.942C-10.018.011-8.325-2.243-7.048-3.693C-7.007-3.74-6.962-3.782-6.913-3.82C-2.705-7.115 0-12.241 0-18L-19.163-18Z";
const DROPLET_RECEIVED =
  "M18.866 0C18.808 0 18.759.039 18.713.075C13.505 4.146 10.831 6.106 7.403 5.993C7.238 5.988 7.16 5.792 7.269 5.668C9.484 3.157 10.216 1.885 10 .942C9.853-.057 7.943-2.582 6.67-4C6.636-4.037 6.601-4.071 6.562-4.102C2.555-7.404 0-12.403 0-18L18.866-18Z";

function Bubble({
  isMine,
  hasTail,
  children,
}: Readonly<{ isMine: boolean; hasTail: boolean; children: ReactNode }>) {
  const fill = isMine ? BLUE : GREY;
  return (
    <div style={{ position: "relative", maxWidth: 262 }}>
      {hasTail && (
        <svg
          width={20}
          height={18 + TAIL_DROP}
          viewBox={`${isMine ? -20 : 0} -18 20 ${18 + TAIL_DROP}`}
          aria-hidden
          style={{
            position: "absolute",
            bottom: -TAIL_DROP,
            [isMine ? "right" : "left"]: 0,
          }}
        >
          <path d={isMine ? DROPLET_SENT : DROPLET_RECEIVED} fill={fill} />
        </svg>
      )}
      <div
        style={{
          position: "relative",
          background: fill,
          color: isMine ? "#FFFFFF" : "#000000",
          padding: "7px 13px",
          borderRadius: 18,
          fontSize: 17,
          lineHeight: "22px",
          wordBreak: "break-word",
        }}
      >
        {children}
      </div>
    </div>
  );
}

/** The grey pill of three dots, with its two small bubbles. */
function Dots({ frame }: Readonly<{ frame: number }>) {
  return (
    <div style={{ position: "relative", width: 58, height: DOTS_HEIGHT }}>
      <div
        style={{
          position: "absolute",
          inset: 0,
          borderRadius: 19,
          background: GREY,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          gap: 5,
        }}
      >
        {[0, 1, 2].map((dot) => {
          const phase = ((frame / 60) * 1.6 - dot * 0.18 + 1) % 1;
          const pulse = Math.sin(Math.min(phase, 0.5) * 2 * Math.PI);
          return (
            <span
              key={dot}
              style={{
                width: 8,
                height: 8,
                borderRadius: 4,
                background: META,
                opacity: 0.45 + 0.5 * pulse,
              }}
            />
          );
        })}
      </div>
      {[
        { offset: -1, size: 13 },
        { offset: -6, size: 6 },
      ].map(({ offset, size }) => (
        <span
          key={size}
          style={{
            position: "absolute",
            left: offset,
            bottom: offset,
            width: size,
            height: size,
            borderRadius: 7,
            background: GREY,
          }}
        />
      ))}
    </div>
  );
}

const RECEIPT: CSSProperties = {
  gridArea: "1 / 1",
  fontSize: 11,
  lineHeight: "13px",
  letterSpacing: "0.006em",
  color: META,
  paddingRight: 1,
  marginTop: 5,
  whiteSpace: "nowrap",
};

/** "Delivered", then "Read", under your last message until it is answered. */
function Receipt({ share, read }: Readonly<{ share: number; read: number }>) {
  return (
    <div
      style={{
        position: "absolute",
        right: 0,
        top: "100%",
        height: RECEIPT_HEIGHT * share,
        overflow: "hidden",
        display: "grid",
        justifyItems: "end",
        paddingTop: TAIL_DROP,
      }}
    >
      <span
        style={{ ...RECEIPT, fontWeight: 600, opacity: share * (1 - read) }}
      >
        Delivered
      </span>
      <span style={{ ...RECEIPT, opacity: share * read }}>
        <b style={{ fontWeight: 600 }}>Read</b> {CLOCK} AM
      </span>
    </div>
  );
}

const landedAge = ({ isTyping, revealFrames, enterFrames }: TimedMessage) =>
  isTyping ? 0 : (revealFrames ?? enterFrames);

interface RowProps {
  message: TimedMessage;
  previous?: TimedMessage;
  next?: TimedMessage;
  /** What it measures once its text is in. */
  height: number;
  frame: number;
}

/** One message making its own room: the thread is pushed up as it grows, never jumps. */
function Row({ message, previous, next, height, frame }: Readonly<RowProps>) {
  const { from, text, isTyping, revealFrames, enterFrames } = message;
  const isMine = from === "me";
  const hadDots = isTyping || revealFrames !== undefined;
  const age = landedAge(message);
  const appear = settle(enterFrames, 12);
  const land = settle(age, 12);
  const content = hadDots
    ? DOTS_HEIGHT + (height - DOTS_HEIGHT) * land
    : height;
  const gap = previous?.from === from ? GAP_SAME : GAP_OTHER;
  const answered = next ? settle(landedAge(next), 12) : 0;
  const receipt = isMine ? settle(age - 21, 8) * (1 - answered) : 0;
  const below = RECEIPT_HEIGHT * receipt;
  const corner = isMine ? "bottom right" : "bottom left";
  const isGrowing = appear < 0.999 || (land > 0 && land < 0.999);

  return (
    <div
      style={{
        position: "relative",
        flexShrink: 0,
        height: (gap + content + below) * appear,
        // Clipped only up and down while it grows, so the tail at its side stays whole.
        clipPath: isGrowing ? `inset(0 -40px -${TAIL_DROP + 2}px)` : undefined,
      }}
    >
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: below,
          display: "flex",
          justifyContent: isMine ? "flex-end" : "flex-start",
        }}
      >
        {!isTyping && (
          <div
            style={{
              position: "relative",
              transform: `scale(${0.9 + 0.1 * land})`,
              transformOrigin: corner,
              opacity: hadDots
                ? clamp01((land - 0.35) / 0.5)
                : Math.min(1, land * 1.6),
            }}
          >
            <Bubble isMine={isMine} hasTail={next?.from !== from}>
              {text}
            </Bubble>
            {receipt > 0.001 && (
              <Receipt share={receipt} read={clamp01((age - 66) / 12)} />
            )}
          </div>
        )}
        {hadDots && land < 0.6 && (
          <div
            style={{
              position: "absolute",
              left: 0,
              bottom: 0,
              transform: `scale(${0.6 + 0.4 * appear})`,
              transformOrigin: corner,
              opacity: isTyping ? appear : 1 - land / 0.6,
            }}
          >
            <Dots frame={frame} />
          </div>
        )}
      </div>
    </div>
  );
}

const ROUND_BUTTON: CSSProperties = {
  ...GLASS,
  position: "absolute",
  top: 65,
  width: CONTROL,
  height: CONTROL,
  borderRadius: CONTROL / 2,
};

function Header({ activity }: Pick<ChatScreenProps, "activity">) {
  return (
    <div
      style={{
        position: "absolute",
        inset: "0 0 auto",
        height: HEADER_HEIGHT,
        zIndex: 20,
      }}
    >
      <svg
        viewBox={`0 0 ${CONTROL} ${CONTROL}`}
        aria-hidden
        style={{ ...ROUND_BUTTON, left: 23 }}
      >
        <path d={BACK_CHEVRON} transform="translate(-273 -315)" fill={ICON} />
      </svg>
      <svg
        viewBox={`0 0 ${CONTROL} ${CONTROL}`}
        fill="none"
        stroke={ICON}
        strokeWidth="1.8"
        aria-hidden
        style={{ ...ROUND_BUTTON, right: 25 }}
      >
        <rect x="10.4" y="15.4" width="17.2" height="14.2" rx="3.8" />
        <path
          d="M29.6 20.6 L33.9 17.8 Q35.1 17.1 35.1 18.5 V26.5 Q35.1 27.9 33.9 27.2 L29.6 24.4 Z"
          strokeLinejoin="round"
        />
      </svg>
      <span
        style={{
          position: "absolute",
          top: 62,
          left: "50%",
          marginLeft: -31.5,
        }}
      >
        <ContactPhoto size={63} activity={activity} />
      </span>
      <div
        style={{
          ...GLASS,
          position: "absolute",
          top: 121,
          left: "50%",
          transform: "translateX(-50%)",
          height: 29,
          borderRadius: 14.5,
          padding: "0 12px 0 16px",
          display: "flex",
          alignItems: "center",
          gap: 11,
          fontSize: 17,
          fontWeight: 500,
        }}
      >
        {CONTACT}
        <svg
          width="6.24"
          height="10.9"
          viewBox="464.705 381.025 6.24 10.9"
          aria-hidden
          style={{ marginTop: 2 }}
        >
          <path d={NAME_CHEVRON} fill="#BFBFBF" />
        </svg>
      </div>
    </div>
  );
}

function Composer() {
  return (
    <div
      style={{
        flexShrink: 0,
        padding: `0 24px ${SAFE_BOTTOM}px 25px`,
        display: "flex",
        gap: 19,
      }}
    >
      <span
        style={{
          ...GLASS,
          width: CONTROL,
          height: CONTROL,
          borderRadius: CONTROL / 2,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <svg
          width="16.52"
          height="16.52"
          viewBox="289.238 676.688 16.52 16.52"
          aria-hidden
        >
          <path d={PLUS} fill="#000" />
        </svg>
      </span>
      <span
        style={{
          ...GLASS,
          flex: 1,
          height: CONTROL,
          borderRadius: CONTROL / 2,
          padding: "0 13px 0 16px",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          fontSize: 17,
          fontWeight: 500,
          color: PLACEHOLDER,
        }}
      >
        iMessage
        <svg width="19.6" height="17.6" viewBox="0 0 19.6 17.6" aria-hidden>
          {[0, 1, 2, 3, 4].map((bar) => (
            <rect
              key={bar}
              x={bar * 4.4}
              y={(17.6 - WAVE[bar]) / 2}
              width={2}
              height={WAVE[bar]}
              rx={1}
              fill={PLACEHOLDER}
            />
          ))}
        </svg>
      </span>
    </div>
  );
}

/** How tall each message is with its text in, laid out where nobody sees it. */
function useHeights(messages: readonly TimedMessage[]) {
  const ref = useRef<HTMLDivElement>(null);
  const [heights, setHeights] = useState<Readonly<Record<string, number>>>({});
  const texts = messages.map(({ id, text }) => `${id}${text}`).join();
  // measured again only when a text changes, not on every frame
  useLayoutEffect(() => {
    if (!ref.current) return;
    const rows = [...ref.current.children] as HTMLElement[];
    setHeights(
      Object.fromEntries(rows.map((row) => [row.dataset.id, row.offsetHeight])),
    );
  }, [texts]);
  const ruler = (
    <div
      ref={ref}
      aria-hidden
      style={{
        position: "absolute",
        visibility: "hidden",
        inset: `0 ${PAD_RIGHT}px auto ${PAD_LEFT}px`,
        display: "flex",
        flexDirection: "column",
        alignItems: "flex-start",
      }}
    >
      {messages.map(({ id, from, text }) => (
        <div key={id} data-id={id}>
          <Bubble isMine={from === "me"} hasTail={false}>
            {text}
          </Bubble>
        </div>
      ))}
    </div>
  );
  return { heights, ruler };
}

/** Messages on iOS 26. */
export function IMessage({
  messages,
  frame,
  activity,
}: Readonly<ChatScreenProps>) {
  const { heights, ruler } = useHeights(messages);
  return (
    <div
      style={{
        position: "relative",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        fontFamily: SYSTEM_FONT,
        color: "#000000",
      }}
    >
      {ruler}
      <div
        style={{
          flex: 1,
          minHeight: 0,
          overflow: "hidden",
          display: "flex",
          flexDirection: "column",
          padding: `${HEADER_HEIGHT + 30}px ${PAD_RIGHT}px 26px ${PAD_LEFT}px`,
        }}
      >
        <p
          style={{
            textAlign: "center",
            fontSize: 12,
            lineHeight: "16px",
            fontWeight: 500,
            color: META,
          }}
        >
          {CLOCK} AM
        </p>
        {messages.map((message, index) => (
          <Row
            key={message.id}
            message={message}
            previous={messages[index - 1]}
            next={messages[index + 1]}
            height={heights[message.id] ?? DOTS_HEIGHT}
            frame={frame}
          />
        ))}
      </div>
      <Header activity={activity} />
      <Composer />
    </div>
  );
}
