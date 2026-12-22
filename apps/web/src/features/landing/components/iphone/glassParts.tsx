/** The Liquid Glass circle and message field the WhatsApp and Telegram skins float over their wallpaper. */

"use client";

import type React from "react";
import { StickerIcon } from "./icons";
import { GLASS } from "./ios26";

export const GLASS_ICON = "#1C1C1E";
export const HEADER_CONTROL = 44;
export const COMPOSER_CONTROL = 40;
/** Space the thread keeps clear under the floating header and over the composer. */
export const GLASS_HEADER_CLEARANCE = 64;
export const GLASS_COMPOSER_CLEARANCE = 60;

/** Under the status bar when the phone draws edge to edge; 0 otherwise. */
export const GLASS_HEADER_CLASS =
  "pointer-events-none absolute inset-x-0 top-[var(--screen-inset-top,0px)] z-10 flex items-center gap-2 px-3 pt-1";
/** Over the home indicator when the phone draws edge to edge; 0 otherwise. */
export const GLASS_COMPOSER_CLASS =
  "absolute inset-x-0 bottom-[var(--screen-inset-bottom,0px)] z-10 flex items-center gap-2 px-3 pb-2";

export interface GlassComposerProps {
  value: string;
  onChange: (value: string) => void;
  onKeyDown: React.KeyboardEventHandler<HTMLInputElement>;
  placeholder: string;
}

export function GlassCircle({
  size,
  fill,
  children,
}: {
  size: number;
  /** A solid fill (Telegram's menu, WhatsApp's mic) instead of glass. */
  fill?: string;
  children: React.ReactNode;
}) {
  return (
    <div
      className="flex shrink-0 items-center justify-center rounded-full"
      style={{
        ...(fill ? { background: fill } : GLASS),
        width: size,
        height: size,
        color: fill ? "#fff" : GLASS_ICON,
      }}
    >
      {children}
    </div>
  );
}

export function GlassField({
  value,
  onChange,
  onKeyDown,
  placeholder,
}: GlassComposerProps) {
  return (
    <div
      className="flex min-w-0 flex-1 items-center rounded-full pr-3 pl-4"
      style={{ ...GLASS, height: COMPOSER_CONTROL, color: "#8E8E93" }}
    >
      <input
        type="text"
        aria-label="Message"
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={onKeyDown}
        className="chat-demo-input min-w-0 flex-1 self-stretch border-0 bg-transparent p-0 outline-none placeholder:text-[#8E8E93]"
        style={{ fontSize: 16, color: "#000", fontFamily: "inherit" }}
      />
      <StickerIcon />
    </div>
  );
}
