import type { ReactNode } from "react";
import { ContactPhoto } from "@/features/landing/components/phone/ContactPhoto";
import { Rows } from "@/features/landing/components/phone/chats/Rows";
import { DISCORD_FONT } from "@/features/landing/components/phone/fonts";
import {
  DiscordGiftIcon,
  GearFilledIcon,
  MicFilledIcon,
  PlusIcon,
  SmileFilledIcon,
} from "@/features/landing/components/phone/icons";
import { LineIcon } from "@/features/landing/components/phone/LineIcon";
import { CONTACT } from "@/features/landing/components/phone/messages";
import type { ChatScreenProps } from "@/features/landing/components/phone/messages.types";
import {
  SAFE_BOTTOM,
  SAFE_TOP,
  SCREEN_WIDTH,
} from "@/features/landing/components/phone/Phone";

/** Measured on a screen 402 points wide, and set a tenth larger to read as well as iMessage. */
const u = (points: number) => (points * SCREEN_WIDTH * 1.1) / 402;
const PAPER = "#1A1A1E";
const INK = "#DFE0E2";
const MUTED = "#96979E";
const ICON = "#ABACB2";
const HEADER = u(55);

const Slot = ({ children }: Readonly<{ children: ReactNode }>) => (
  <span style={{ display: "flex", justifyContent: "center", width: u(40) }}>
    {children}
  </span>
);

/** Discord on iOS, as a direct message. */
export function Discord({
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
        padding: `${SAFE_TOP + HEADER + u(18)}px ${u(16)}px 0`,
        background: PAPER,
        color: INK,
        fontFamily: DISCORD_FONT,
      }}
    >
      <Rows
        messages={messages}
        frame={frame}
        names={{ me: "you", them: CONTACT }}
        muted={MUTED}
        tag={
          <span
            style={{
              padding: `0 ${u(5)}px`,
              borderRadius: u(4),
              background: "#5865F2",
              color: "#FFFFFF",
              fontSize: u(12),
              lineHeight: `${u(17)}px`,
              fontWeight: 700,
            }}
          >
            APP
          </span>
        }
        look={{
          gap: u(18),
          photo: { size: u(40), radius: u(40), gap: u(12) },
          name: {
            fontSize: u(16),
            lineHeight: `${u(21)}px`,
            fontWeight: 600,
            color: "#FFFFFF",
          },
          timeSize: u(12.5),
          text: { fontSize: u(16), lineHeight: `${u(21)}px` },
        }}
      />
      <div
        style={{
          position: "absolute",
          top: 0,
          left: 0,
          right: 0,
          display: "flex",
          alignItems: "center",
          height: SAFE_TOP + HEADER,
          padding: `${SAFE_TOP}px ${u(21)}px 0 ${u(16)}px`,
          borderBottom: "1px solid #29292D",
          background: PAPER,
          color: ICON,
        }}
      >
        <LineIcon name="back" size={u(26)} />
        <span style={{ position: "relative", marginLeft: u(14) }}>
          <ContactPhoto size={u(34)} activity={activity} />
          <span
            style={{
              position: "absolute",
              right: u(-3),
              bottom: u(-3),
              width: u(16),
              height: u(16),
              borderRadius: u(16),
              border: `${u(3)}px solid ${PAPER}`,
              background: "#3DA55D",
            }}
          />
        </span>
        <span style={{ flex: 1, marginLeft: u(12), color: MUTED }}>
          <span
            style={{
              display: "flex",
              alignItems: "center",
              gap: u(2),
              fontSize: u(18),
              lineHeight: `${u(21)}px`,
            }}
          >
            <span style={{ color: "#FFFFFF", fontWeight: 700 }}>{CONTACT}</span>
            <LineIcon name="chevron" size={u(18)} />
          </span>
          <span
            style={{
              display: "block",
              fontSize: u(13),
              lineHeight: `${u(17)}px`,
            }}
          >
            {isTyping ? "typing…" : "Online"}
          </span>
        </span>
        <LineIcon name="search" size={u(22)} />
        <span style={{ marginLeft: u(24) }}>
          <GearFilledIcon size={u(21)} />
        </span>
      </div>
      <div
        style={{
          position: "absolute",
          left: u(16),
          right: u(16),
          bottom: SAFE_BOTTOM,
          display: "flex",
          alignItems: "center",
          height: u(58),
          borderRadius: u(19),
          border: "1px solid #2C2C31",
          background: "#242429",
          padding: `0 ${u(7)}px`,
          color: ICON,
        }}
      >
        <Slot>
          <PlusIcon size={u(24)} />
        </Slot>
        <span
          style={{
            flex: 1,
            fontSize: u(16),
            whiteSpace: "nowrap",
            color: MUTED,
          }}
        >
          Message @{CONTACT}
        </span>
        <Slot>
          <DiscordGiftIcon size={u(20)} />
        </Slot>
        <Slot>
          <SmileFilledIcon size={u(19)} />
        </Slot>
        <Slot>
          <MicFilledIcon size={u(20)} />
        </Slot>
      </div>
    </div>
  );
}
