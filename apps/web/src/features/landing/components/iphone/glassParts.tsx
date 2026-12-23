/** The Liquid Glass circle and message field the WhatsApp and Telegram skins float over their wallpaper. */

"use client";

import type React from "react";
import { COMPOSER_CONTROL, GLASS, GLASS_ICON } from "./glass";
import { StickerIcon } from "./icons";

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
