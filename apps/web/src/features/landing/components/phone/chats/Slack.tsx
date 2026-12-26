import type { CSSProperties, ReactNode } from "react";
import { ContactPhoto } from "@/features/landing/components/phone/ContactPhoto";
import { Rows } from "@/features/landing/components/phone/chats/Rows";
import { SLACK_FONT } from "@/features/landing/components/phone/fonts";
import { DARK_GLASS } from "@/features/landing/components/phone/glass";
import {
  BackIcon,
  PlusIcon,
  SendFilledIcon,
} from "@/features/landing/components/phone/icons";
import { LineIcon } from "@/features/landing/components/phone/LineIcon";
import { CONTACT } from "@/features/landing/components/phone/messages";
import type { ChatScreenProps } from "@/features/landing/components/phone/messages.types";
import {
  SAFE_TOP,
  SCREEN_WIDTH,
} from "@/features/landing/components/phone/Phone";

/** Measured on a screen 402 points wide, and set a tenth larger to read as well as iMessage. */
const u = (points: number) => (points * SCREEN_WIDTH * 1.1) / 402;
const PAPER = "#1A1C20";
const INK = "#F8F8F8";
const MUTED = "#9A9B9F";
const TOOL = "#B9BABD";
const PICKED = "#98DDFC";
const HEADER = u(44);
const TAB_BAR = u(62);
const TAB_BAR_INSET = u(19);
const CENTRED: CSSProperties = {
  display: "flex",
  alignItems: "center",
  justifyContent: "center",
};
const ROUND: CSSProperties = {
  ...DARK_GLASS,
  ...CENTRED,
  flexShrink: 0,
  width: HEADER,
  height: HEADER,
  borderRadius: HEADER,
};
const TABS = [
  { label: "Home", icon: "home" },
  { label: "DMs", icon: "chats" },
  { label: "Activity", icon: "bell" },
  { label: "Search", icon: "search" },
] as const;
const PICKED_TAB = "DMs";

const Tool = ({ children }: Readonly<{ children: ReactNode }>) => (
  <span style={{ ...CENTRED, width: u(41) }}>{children}</span>
);

function TabBar() {
  return (
    <div
      style={{
        ...DARK_GLASS,
        position: "absolute",
        left: TAB_BAR_INSET,
        right: TAB_BAR_INSET,
        bottom: TAB_BAR_INSET,
        display: "flex",
        height: TAB_BAR,
        borderRadius: TAB_BAR,
        padding: u(4),
      }}
    >
      {TABS.map(({ label, icon }) => {
        const isPicked = label === PICKED_TAB;
        return (
          <span
            key={label}
            style={{
              ...CENTRED,
              flex: 1,
              flexDirection: "column",
              borderRadius: TAB_BAR,
              background: isPicked ? "#1D2127" : undefined,
              color: isPicked ? PICKED : "#FFFFFF",
              fontSize: u(12),
              lineHeight: `${u(15)}px`,
              fontWeight: 700,
            }}
          >
            <LineIcon name={icon} size={u(25)} />
            {label}
          </span>
        );
      })}
    </div>
  );
}

/** Slack on iOS 26, as a direct message. */
export function Slack({
  messages,
  frame,
  activity,
}: Readonly<ChatScreenProps>) {
  return (
    <div
      style={{
        position: "relative",
        height: "100%",
        padding: `${SAFE_TOP + HEADER + u(20)}px ${u(16)}px 0`,
        background: PAPER,
        color: INK,
        fontFamily: SLACK_FONT,
      }}
    >
      <Rows
        messages={messages}
        frame={frame}
        names={{ me: "You", them: CONTACT }}
        muted={MUTED}
        tag={
          <span
            style={{
              padding: `0 ${u(4)}px`,
              borderRadius: u(4),
              background: "#071A29",
              color: "#53A2CA",
              fontSize: u(12),
              lineHeight: `${u(19)}px`,
              fontWeight: 700,
            }}
          >
            AGENT
          </span>
        }
        look={{
          gap: u(16),
          photo: { size: u(36), radius: u(8), gap: u(8) },
          name: { fontSize: u(17), lineHeight: `${u(20)}px`, fontWeight: 900 },
          timeSize: u(12),
          text: {
            marginTop: u(2),
            fontSize: u(17),
            lineHeight: `${u(22)}px`,
          },
        }}
      />
      <div
        style={{
          position: "absolute",
          top: SAFE_TOP,
          left: u(16),
          right: u(16),
          display: "flex",
          gap: u(12),
        }}
      >
        <span style={ROUND}>
          <BackIcon size={u(21)} />
        </span>
        <span
          style={{
            ...ROUND,
            flex: 1,
            justifyContent: "flex-start",
            gap: u(8),
            padding: `0 ${u(4)}px`,
          }}
        >
          <ContactPhoto size={u(36)} activity={activity} />
          <span style={{ fontSize: u(15), lineHeight: `${u(18)}px` }}>
            <span style={{ display: "block", fontWeight: 700 }}>{CONTACT}</span>
            <span
              style={{ display: "block", fontSize: u(14), color: "#D4D5D7" }}
            >
              Chat
            </span>
          </span>
        </span>
        <span style={ROUND}>
          <LineIcon name="clock" size={u(19)} weight={2.2} />
        </span>
      </div>
      <div
        style={{
          ...DARK_GLASS,
          position: "absolute",
          left: u(8),
          right: u(8),
          bottom: TAB_BAR_INSET + TAB_BAR + u(8),
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          height: u(105),
          borderRadius: u(24),
          padding: `${u(20)}px ${u(6)}px ${u(8)}px`,
          color: TOOL,
        }}
      >
        <span style={{ paddingLeft: u(10), fontSize: u(17), color: MUTED }}>
          Message {CONTACT}
        </span>
        <span style={{ display: "flex", alignItems: "center", height: u(36) }}>
          <Tool>
            <span
              style={{
                ...CENTRED,
                width: u(36),
                height: u(36),
                borderRadius: u(36),
                background: "rgba(255,255,255,0.06)",
              }}
            >
              <PlusIcon size={u(21)} />
            </span>
          </Tool>
          <Tool>
            <span style={{ fontSize: u(20) }}>Aa</span>
          </Tool>
          <Tool>
            <LineIcon name="smile" size={u(21)} weight={1.7} />
          </Tool>
          <Tool>
            <LineIcon name="at" size={u(21)} weight={1.7} />
          </Tool>
          <span
            style={{ marginLeft: "auto", marginRight: u(10), color: "#5A5D62" }}
          >
            <SendFilledIcon size={u(19)} />
          </span>
        </span>
      </div>
      <TabBar />
    </div>
  );
}
