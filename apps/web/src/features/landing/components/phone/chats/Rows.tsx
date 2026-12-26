import Image from "next/image";
import type { CSSProperties, ReactNode } from "react";
import { Arriving } from "@/features/landing/components/phone/Arriving";
import { BreathingDots } from "@/features/landing/components/phone/bubbles";
import {
  CLOCK,
  CONTACT_PHOTO,
  toRuns,
} from "@/features/landing/components/phone/messages";
import type { TimedMessage } from "@/features/landing/components/phone/messages.types";

const PHOTOS = { me: "/images/avatars/default.webp", them: CONTACT_PHOTO };

interface RowsProps {
  messages: readonly TimedMessage[];
  frame: number;
  /** What this app calls the two of them. */
  names: { me: string; them: string };
  /** Its mark for someone who is not a person. */
  tag: ReactNode;
  muted: string;
  look: {
    /** Between one person's messages and the next one's. */
    gap: number;
    photo: { size: number; radius: number; gap: number };
    name: CSSProperties;
    timeSize: number;
    text: CSSProperties;
  };
}

/** A chat in rows, as Slack and Discord have them: a photo, a name, and everything they said. */
export function Rows({
  messages,
  frame,
  names,
  tag,
  muted,
  look: { gap, photo, name, timeSize, text },
}: Readonly<RowsProps>) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap }}>
      {toRuns(messages).map(({ id, from, items }) => (
        <div key={id} style={{ display: "flex", gap: photo.gap }}>
          <Image
            src={PHOTOS[from]}
            alt=""
            width={80}
            height={80}
            style={{
              width: photo.size,
              height: photo.size,
              borderRadius: photo.radius,
              flexShrink: 0,
            }}
          />
          <div style={{ flex: 1, minWidth: 0 }}>
            <p style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span style={name}>{names[from]}</span>
              {from === "them" && tag}
              <span style={{ fontSize: timeSize, color: muted }}>{CLOCK}</span>
            </p>
            {items.map((message) => (
              <Arriving
                key={message.id}
                enterFrames={message.enterFrames}
                from="them"
                maxWidth="100%"
              >
                <p style={{ ...text, wordBreak: "break-word" }}>
                  {message.isTyping ? (
                    <BreathingDots color={muted} frame={frame} />
                  ) : (
                    message.text
                  )}
                </p>
              </Arriving>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
