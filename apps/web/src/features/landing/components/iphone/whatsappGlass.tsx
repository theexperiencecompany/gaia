/** WhatsApp's iOS 26 floating glass header and composer, from a current iPhone screenshot. */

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
import { BackChevron, CameraIcon, MicIcon } from "./icons";
import { GLASS } from "./ios26";

/** WhatsApp: back circle, an avatar-and-name pill, and a video-and-call pill on the right. */
export function WhatsAppGlassHeader({
  title,
  avatar,
}: {
  title: string;
  avatar: string;
}) {
  return (
    <div className={GLASS_HEADER_CLASS}>
      <GlassCircle size={HEADER_CONTROL}>
        <BackChevron />
      </GlassCircle>
      <div
        className="flex items-center gap-2 rounded-full p-1 pr-4"
        style={{ ...GLASS, height: HEADER_CONTROL }}
      >
        <Image
          src={avatar}
          alt=""
          width={36}
          height={36}
          className="rounded-full object-cover"
        />
        <span style={{ fontSize: 16, fontWeight: 600, color: GLASS_ICON }}>
          {title}
        </span>
      </div>
      <div
        className="ml-auto flex items-center gap-5 rounded-full px-4"
        style={{ ...GLASS, height: HEADER_CONTROL, color: GLASS_ICON }}
      >
        <svg width="26" height="18" viewBox="0 0 26 18" aria-hidden="true">
          <rect
            x="1"
            y="1"
            width="17"
            height="16"
            rx="4"
            stroke="currentColor"
            strokeWidth="1.9"
            fill="none"
          />
          <path
            d="m18 7 6-3.5v11L18 11"
            stroke="currentColor"
            strokeWidth="1.9"
            fill="none"
            strokeLinejoin="round"
          />
        </svg>
        <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true">
          <path
            d="M21 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 1.1 4.2 2 2 0 0 1 3.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L7 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2Z"
            stroke="currentColor"
            strokeWidth="1.8"
            fill="none"
            strokeLinejoin="round"
          />
        </svg>
      </div>
    </div>
  );
}

/** WhatsApp: plus, the field with its sticker, camera, and the green mic. */
export function WhatsAppGlassComposer(props: GlassComposerProps) {
  return (
    <div className={GLASS_COMPOSER_CLASS}>
      <GlassCircle size={COMPOSER_CONTROL}>
        <svg width="18" height="18" viewBox="0 0 14 14" aria-hidden="true">
          <path
            d="M7 1v12M1 7h12"
            stroke={GLASS_ICON}
            strokeWidth="1.6"
            strokeLinecap="round"
          />
        </svg>
      </GlassCircle>
      <GlassField {...props} />
      <GlassCircle size={COMPOSER_CONTROL}>
        <CameraIcon size={20} />
      </GlassCircle>
      <GlassCircle size={COMPOSER_CONTROL} fill="#1DAA61">
        <MicIcon size={19} />
      </GlassCircle>
    </div>
  );
}
