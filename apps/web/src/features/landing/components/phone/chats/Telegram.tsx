import type { CSSProperties } from "react";
import { Arriving } from "@/features/landing/components/phone/Arriving";
import { TalkingBubble } from "@/features/landing/components/phone/bubbles";
import { ContactPhoto } from "@/features/landing/components/phone/ContactPhoto";
import { GLASS } from "@/features/landing/components/phone/glass";
import {
  AttachmentIcon,
  BackIcon,
  MicIcon,
  RoundStickerIcon,
} from "@/features/landing/components/phone/icons";
import {
  CLOCK,
  CONTACT,
  receiptOf,
  toRuns,
} from "@/features/landing/components/phone/messages";
import type { ChatScreenProps } from "@/features/landing/components/phone/messages.types";
import {
  SAFE_BOTTOM,
  SAFE_TOP,
  SCREEN_WIDTH,
  SYSTEM_FONT,
} from "@/features/landing/components/phone/Phone";

/** The app is drawn for a screen 375 points wide, and set a tenth larger to read as well as iMessage. */
const u = (points: number) => (points * SCREEN_WIDTH * 1.1) / 375;
const INK = "#0B141A";
const META = "#8E8E93";
const STATUS = "rgba(11,20,26,0.55)";
const SENT_META = "#2DA430";
const WALLPAPER = "#9CC5E8";
const DOODLE = "url(/images/landing/chat/telegram-doodle.webp)";
const DOODLE_SIZE = "480px 752px";
const DOODLE_OPACITY = 0.5;
const CONTROL = u(42);
const BAR: CSSProperties = {
  position: "absolute",
  left: u(14),
  right: u(14),
  display: "flex",
  alignItems: "center",
  gap: u(8),
};
const ROUND: CSSProperties = {
  ...GLASS,
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
  flexShrink: 0,
  width: CONTROL,
  height: CONTROL,
  borderRadius: CONTROL,
};
const PILL: CSSProperties = {
  ...GLASS,
  display: "flex",
  alignItems: "center",
  height: CONTROL,
  borderRadius: CONTROL,
};

/** Two ticks, green once it is read. */
function Ticks({
  receipt,
}: Readonly<{ receipt: ReturnType<typeof receiptOf> }>) {
  return (
    <svg
      width={u(15)}
      height={u(15) * 0.62}
      viewBox="0 0 18 11"
      fill={receipt === "read" ? "#21C004" : META}
      aria-hidden
    >
      <path d="M6.9 7.1 3.4 4 2.2 5.1 6.9 9.4 13.4 1.7 12.2 0.6Z" />
      <path d="M12.4 7.1 9 4 7.8 5.1 12.4 9.4 18 1.7 16.8 0.6Z" />
    </svg>
  );
}

/** Telegram on iOS 26. */
export function Telegram({
  messages,
  frame,
  activity,
}: Readonly<ChatScreenProps>) {
  const isTyping = messages.some((message) => message.isTyping);
  return (
    <div
      style={{
        position: "relative",
        height: "100%",
        fontFamily: SYSTEM_FONT,
        color: INK,
        background: WALLPAPER,
      }}
    >
      <div
        style={{
          position: "absolute",
          inset: 0,
          backgroundImage: DOODLE,
          backgroundSize: DOODLE_SIZE,
          opacity: DOODLE_OPACITY,
        }}
      />
      <div
        style={{
          position: "relative",
          display: "flex",
          flexDirection: "column",
          gap: u(12),
          padding: `${SAFE_TOP + CONTROL + u(22)}px ${u(14)}px 0`,
        }}
      >
        {toRuns(messages).map(({ id: runId, from, items }) => {
          const isMine = from === "me";
          return (
            <div
              key={runId}
              style={{ display: "flex", flexDirection: "column", gap: u(2) }}
            >
              {items.map((message) => (
                <Arriving
                  key={message.id}
                  enterFrames={message.enterFrames}
                  from={from}
                  maxWidth="90%"
                >
                  <TalkingBubble
                    look={{
                      isMine,
                      background: isMine ? "#D9FDD3" : "#FFFFFF",
                      color: INK,
                      radius: u(18),
                      padding: `${u(6)}px ${u(9)}px ${u(7)}px ${u(10)}px`,
                      fontSize: u(17),
                      lineHeight: u(22),
                      tailScale: 1,
                    }}
                    hasTail
                    isTyping={message.isTyping ?? false}
                    revealFrames={message.revealFrames}
                    dots={{ color: META, size: u(6) }}
                    frame={frame}
                    meta={{
                      width:
                        CLOCK.length * u(6.4) + (isMine ? u(17) : 0) + u(8),
                      right: u(9),
                      bottom: u(3),
                      node: (
                        <span
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: u(3),
                            fontSize: u(11),
                            lineHeight: `${u(14)}px`,
                            color: isMine ? SENT_META : META,
                          }}
                        >
                          {CLOCK}
                          {isMine && (
                            <Ticks receipt={receiptOf(message, messages)} />
                          )}
                        </span>
                      ),
                    }}
                  >
                    {message.text}
                  </TalkingBubble>
                </Arriving>
              ))}
            </div>
          );
        })}
      </div>
      <div style={{ ...BAR, top: SAFE_TOP, justifyContent: "space-between" }}>
        <span style={ROUND}>
          <BackIcon size={u(20)} />
        </span>
        <span
          style={{
            ...PILL,
            flexDirection: "column",
            justifyContent: "center",
            padding: `0 ${u(26)}px`,
          }}
        >
          <span style={{ fontSize: u(15.5), lineHeight: 1.2, fontWeight: 600 }}>
            {CONTACT}
          </span>
          <span style={{ fontSize: u(11.5), lineHeight: 1.25, color: STATUS }}>
            {isTyping ? "typing…" : "last seen recently"}
          </span>
        </span>
        <span style={ROUND}>
          <ContactPhoto size={u(37)} activity={activity} />
        </span>
      </div>
      <div style={{ ...BAR, bottom: SAFE_BOTTOM }}>
        <span style={ROUND}>
          <AttachmentIcon size={u(21)} />
        </span>
        <span
          style={{
            ...PILL,
            flex: 1,
            justifyContent: "space-between",
            padding: `0 ${u(11)}px 0 ${u(16)}px`,
            fontSize: u(17),
            color: STATUS,
          }}
        >
          Message
          <RoundStickerIcon size={u(23)} />
        </span>
        <span style={ROUND}>
          <MicIcon size={u(21)} />
        </span>
      </div>
    </div>
  );
}
