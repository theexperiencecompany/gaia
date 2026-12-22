/** Telegram's iOS 26 floating glass header and composer, from a current iPhone screenshot. */

"use client";

import Image from "next/image";
import {
  COMPOSER_CONTROL,
  GLASS_COMPOSER_CLASS,
  GLASS_HEADER_CLASS,
  GLASS_ICON,
  GlassCircle,
  type GlassComposerProps,
  GlassField,
  HEADER_CONTROL,
} from "./glassParts";
import { AttachmentIcon, BackChevron, MicIcon } from "./icons";
import { GLASS } from "./ios26";

/** Telegram: back circle, a centred title-and-status pill, the avatar on the right. */
export function TelegramGlassHeader({
  title,
  subtitle,
  avatar,
}: {
  title: string;
  subtitle: string;
  avatar: string;
}) {
  return (
    <div className={GLASS_HEADER_CLASS}>
      <GlassCircle size={HEADER_CONTROL}>
        <BackChevron />
      </GlassCircle>
      <div
        className="mx-auto flex flex-col items-center justify-center rounded-full px-8"
        style={{ ...GLASS, height: HEADER_CONTROL, color: GLASS_ICON }}
      >
        <span style={{ fontSize: 15, fontWeight: 600, lineHeight: "18px" }}>
          {title}
        </span>
        <span style={{ fontSize: 12, lineHeight: "14px", color: "#8E8E93" }}>
          {subtitle}
        </span>
      </div>
      <Image
        src={avatar}
        alt=""
        width={HEADER_CONTROL}
        height={HEADER_CONTROL}
        className="shrink-0 rounded-full object-cover"
        style={{ boxShadow: "0 0 0 1.5px rgba(255,255,255,0.8)" }}
      />
    </div>
  );
}

/** Telegram: the blue menu button, attach, the field with its sticker, and the mic. */
export function TelegramGlassComposer(props: GlassComposerProps) {
  return (
    <div className={GLASS_COMPOSER_CLASS}>
      <GlassCircle size={COMPOSER_CONTROL} fill="#3E88F7">
        <svg width="16" height="12" viewBox="0 0 16 12" aria-hidden="true">
          <path
            d="M1 1h14M1 6h14M1 11h14"
            stroke="#fff"
            strokeWidth="1.9"
            strokeLinecap="round"
          />
        </svg>
      </GlassCircle>
      <GlassCircle size={COMPOSER_CONTROL}>
        <AttachmentIcon size={20} />
      </GlassCircle>
      <GlassField {...props} />
      <GlassCircle size={COMPOSER_CONTROL}>
        <MicIcon size={20} />
      </GlassCircle>
    </div>
  );
}
