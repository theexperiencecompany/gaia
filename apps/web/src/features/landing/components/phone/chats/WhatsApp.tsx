import type { CSSProperties } from "react";
import { Arriving } from "@/features/landing/components/phone/Arriving";
import { TalkingBubble } from "@/features/landing/components/phone/bubbles";
import { ContactPhoto } from "@/features/landing/components/phone/ContactPhoto";
import { GLASS } from "@/features/landing/components/phone/glass";
import {
  BackIcon,
  CameraIcon,
  MicFilledIcon,
  PhoneCallIcon,
  PlusIcon,
  StickerIcon,
  VideoIcon,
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
const META = "#667781";
const PLACEHOLDER = "rgba(11,20,26,0.6)";
const GREEN = "#1DAA61";
const WALLPAPER = "#EFE7DD";
const DOODLE = "url(/images/landing/chat/whatsapp-doodle.webp)";
const DOODLE_SIZE = "404px 695px";
const DOODLE_OPACITY = 0.55;
const CONTROL = u(40);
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
const COMPOSER = u(48);

/** One grey tick when it is sent, two when it arrives, blue once it is read. */
function Ticks({
  receipt,
}: Readonly<{ receipt: ReturnType<typeof receiptOf> }>) {
  return (
    <svg
      width={u(15)}
      height={u(15) * 0.72}
      viewBox="0 0 17 12"
      fill={receipt === "read" ? "#53BDEB" : "currentColor"}
      aria-hidden
    >
      <path d="M11.4 1.2 5.1 7.3 2.7 4.9 1.4 6.2 5.1 9.8 12.7 2.5Z" />
      {receipt !== "sent" && (
        <path
          d="M16.4 1.2 10.1 7.3 9.2 6.4 7.9 7.7 10.1 9.8 17.7 2.5Z"
          transform="translate(-1.2 .3)"
        />
      )}
    </svg>
  );
}

/** WhatsApp on iOS 26, with the one-piece message bar it moved to in December 2026. */
export function WhatsApp({
  messages,
  frame,
  activity,
}: Readonly<ChatScreenProps>) {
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
              {items.map((message, index) => (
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
                      radius: u(16),
                      padding: `${u(6)}px ${u(9)}px ${u(7)}px ${u(10)}px`,
                      fontSize: u(17),
                      lineHeight: u(22),
                      tailScale: 0.85,
                    }}
                    hasTail={index === items.length - 1}
                    isTyping={message.isTyping ?? false}
                    revealFrames={message.revealFrames}
                    dots={{ color: META, size: u(6) }}
                    frame={frame}
                    meta={{
                      width:
                        CLOCK.length * u(6.9) + (isMine ? u(18) : 0) + u(8),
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
                            color: META,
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
      <div style={{ ...BAR, top: SAFE_TOP }}>
        <span style={ROUND}>
          <BackIcon size={u(20)} />
        </span>
        <span
          style={{
            ...PILL,
            gap: u(8),
            padding: `0 ${u(16)}px 0 ${u(4)}px`,
            fontSize: u(16),
            fontWeight: 600,
          }}
        >
          <ContactPhoto size={u(32)} activity={activity} />
          {CONTACT}
        </span>
        <span
          style={{
            ...PILL,
            gap: u(20),
            marginLeft: "auto",
            padding: `0 ${u(14)}px`,
          }}
        >
          <VideoIcon size={u(23)} />
          <PhoneCallIcon size={u(19)} />
        </span>
      </div>
      <div
        style={{
          ...BAR,
          ...GLASS,
          bottom: SAFE_BOTTOM,
          height: COMPOSER,
          borderRadius: COMPOSER,
          gap: u(16),
          padding: `0 ${u(6)}px 0 ${u(14)}px`,
        }}
      >
        <PlusIcon size={u(22)} />
        <span style={{ flex: 1, fontSize: u(17), color: PLACEHOLDER }}>
          Message
        </span>
        <StickerIcon size={u(22)} />
        <CameraIcon size={u(23)} />
        <span
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            width: u(36),
            height: u(36),
            borderRadius: 9999,
            background: GREEN,
            color: "#FFFFFF",
          }}
        >
          <MicFilledIcon size={u(19)} />
        </span>
      </div>
    </div>
  );
}
