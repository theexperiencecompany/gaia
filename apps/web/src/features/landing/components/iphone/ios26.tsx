/**
 * iOS 26 "Liquid Glass" iMessage chrome, ported from keyloom's IMessageThread
 * scene: the glass header (back, avatar, name pill, FaceTime), the droplet
 * bubble tail and the floating glass composer.
 */

"use client";

import Image from "next/image";
import type React from "react";

export const IOS26_BLUE = "#0088FF";
export const IOS26_RECEIVED = "#E9E9EB";
const IOS26_ICON = "#404040";
const IOS26_PLACEHOLDER = "#CCCCCC";

/** The Liquid Glass fill every floating control shares. */
export const GLASS: React.CSSProperties = {
  background: [
    "linear-gradient(180deg, rgba(255,255,255,0.65) 0%, rgba(255,255,255,0) 55%)",
    "linear-gradient(180deg, rgba(252,252,254,0.62) 0%, rgba(238,239,244,0.62) 100%)",
  ].join(", "),
  boxShadow: [
    "0 0 0 0.5px rgba(0,0,0,0.08)",
    "inset 0 1px 0.5px rgba(255,255,255,0.95)",
    "inset 0 -1px 1px rgba(255,255,255,0.6)",
    "inset 0 0 6px rgba(255,255,255,0.45)",
    "0 1px 2px rgba(0,0,0,0.06)",
    "0 6px 22px rgba(0,0,0,0.08)",
  ].join(", "),
  // The wallpaper behind reads as a soft, brighter blur, as Liquid Glass refracts it.
  backdropFilter: "blur(14px) saturate(180%)",
  WebkitBackdropFilter: "blur(14px) saturate(180%)",
};

const DROPLET_SENT =
  "M-19.163 0C-19.104 0-19.053.04-19.006.076C-13.716 4.147-11.001 6.107-7.519 5.993C-7.352 5.988-7.274 5.79-7.385 5.666C-9.634 3.156-10.376 1.884-10.157.942C-10.018.011-8.325-2.243-7.048-3.693C-7.007-3.74-6.962-3.782-6.913-3.82C-2.705-7.115 0-12.241 0-18L-19.163-18Z";
const DROPLET_RECEIVED =
  "M18.866 0C18.808 0 18.759.039 18.713.075C13.505 4.146 10.831 6.106 7.403 5.993C7.238 5.988 7.16 5.792 7.269 5.668C9.484 3.157 10.216 1.885 10 .942C9.853-.057 7.943-2.582 6.67-4C6.636-4.037 6.601-4.071 6.562-4.102C2.555-7.404 0-12.403 0-18L18.866-18Z";
const DROPLET_W = 20;
/** How far the droplet hangs below its bubble; the next bubble leaves room for it. */
export const DROPLET_DROP = 6;

/** The iOS 26 tail; render it before the bubble body so the body paints over it. */
export function DropletTail({
  from,
  color,
}: {
  from: "me" | "them";
  color: string;
}) {
  const sent = from === "me";
  return (
    <svg
      width={DROPLET_W}
      height={18 + DROPLET_DROP}
      viewBox={`${sent ? -DROPLET_W : 0} -18 ${DROPLET_W} ${18 + DROPLET_DROP}`}
      style={{
        position: "absolute",
        bottom: -DROPLET_DROP,
        [sent ? "right" : "left"]: 0,
        display: "block",
      }}
      aria-hidden="true"
    >
      <path d={sent ? DROPLET_SENT : DROPLET_RECEIVED} fill={color} />
    </svg>
  );
}

// Header geometry from keyloom's iOS 26 reference (pt on a 370pt screen), measured
// from the bottom of the 54pt status bar the mockup already draws.
const BUTTON = 45;
const BUTTON_TOP = 11;
const BUTTON_INSET = 23;
const AVATAR = 63;
const AVATAR_TOP = 8;
const PILL_TOP = 67;
const PILL_H = 29;
/** Room under the pill for its contact shadow before the thread starts. */
const HEADER_H = PILL_TOP + PILL_H + 8;
const FADE_H = 85;

const BACK_CHEVRON =
  "M288.793 339.007C288.793 338.841 288.821 338.691 288.876 338.559C288.937 338.426 289.031 338.299 289.158 338.177L297.567 330.05C297.772 329.846 298.023 329.743 298.322 329.743C298.521 329.743 298.701 329.793 298.862 329.893C299.028 329.987 299.158 330.114 299.252 330.274C299.352 330.435 299.401 330.615 299.401 330.814C299.401 331.107 299.293 331.365 299.078 331.586L291.375 339.007L299.078 346.419C299.293 346.641 299.401 346.898 299.401 347.191C299.401 347.396 299.352 347.579 299.252 347.739C299.158 347.905 299.028 348.035 298.862 348.129C298.701 348.223 298.521 348.271 298.322 348.271C298.023 348.271 297.772 348.168 297.567 347.963L289.158 339.837C289.031 339.715 288.937 339.588 288.876 339.455C288.821 339.317 288.793 339.167 288.793 339.007Z";
const NAME_CHEVRON =
  "M470.945 386.475C470.945 386.377 470.929 386.289 470.896 386.211C470.861 386.133 470.805 386.058 470.73 385.986L465.784 381.206C465.664 381.086 465.516 381.025 465.34 381.025C465.223 381.025 465.117 381.055 465.022 381.113C464.925 381.169 464.848 381.243 464.793 381.338C464.734 381.432 464.705 381.538 464.705 381.655C464.705 381.828 464.769 381.979 464.896 382.109L469.427 386.475L464.896 390.835C464.769 390.965 464.705 391.117 464.705 391.289C464.705 391.41 464.734 391.517 464.793 391.611C464.848 391.709 464.925 391.785 465.022 391.841C465.117 391.896 465.223 391.924 465.34 391.924C465.516 391.924 465.664 391.864 465.784 391.743L470.73 386.963C470.805 386.891 470.861 386.816 470.896 386.738C470.929 386.657 470.945 386.569 470.945 386.475Z";

function GlassButton({
  side,
  children,
}: {
  side: "left" | "right";
  children: React.ReactNode;
}) {
  return (
    <div
      className="absolute rounded-full"
      style={{
        ...GLASS,
        top: BUTTON_TOP,
        [side]: BUTTON_INSET,
        width: BUTTON,
        height: BUTTON,
      }}
    >
      <svg
        width={BUTTON}
        height={BUTTON}
        viewBox={`0 0 ${BUTTON} ${BUTTON}`}
        className="block"
        aria-hidden="true"
      >
        {children}
      </svg>
    </div>
  );
}

/** iOS 26 has no header bar: glass back and FaceTime circles, the avatar, a glass name pill overlapping it. */
export function IMessageGlassHeader({
  title,
  avatar,
}: {
  title: string;
  avatar: string;
}) {
  return (
    <div
      className="relative z-10 shrink-0 bg-white"
      style={{ height: HEADER_H }}
    >
      <GlassButton side="left">
        <path
          d={BACK_CHEVRON}
          transform="translate(-273 -315)"
          fill={IOS26_ICON}
        />
      </GlassButton>
      <GlassButton side="right">
        <rect
          x="10.4"
          y="15.4"
          width="17.2"
          height="14.2"
          rx="3.8"
          fill="none"
          stroke={IOS26_ICON}
          strokeWidth="1.8"
        />
        <path
          d="M29.6 20.6 L33.9 17.8 Q35.1 17.1 35.1 18.5 V26.5 Q35.1 27.9 33.9 27.2 L29.6 24.4 Z"
          fill="none"
          stroke={IOS26_ICON}
          strokeWidth="1.8"
          strokeLinejoin="round"
        />
      </GlassButton>
      <Image
        src={avatar}
        alt=""
        width={AVATAR}
        height={AVATAR}
        sizes={`${AVATAR}px`}
        className="absolute left-1/2 -translate-x-1/2 rounded-full object-cover"
        style={{
          top: AVATAR_TOP,
          width: AVATAR,
          height: AVATAR,
          boxShadow:
            "0 0 0 1px rgba(255,255,255,0.6), 0 5px 40px rgba(0,0,0,0.08)",
        }}
      />
      <div
        className="absolute left-1/2 flex -translate-x-1/2 items-center rounded-full whitespace-nowrap"
        style={{
          ...GLASS,
          top: PILL_TOP,
          height: PILL_H,
          gap: 11,
          padding: "0 12px 0 16px",
          fontSize: 17,
          fontWeight: 500,
          color: "#000",
        }}
      >
        <span>{title}</span>
        <svg
          width="6.24"
          height="10.9"
          viewBox="464.705 381.025 6.24 10.9"
          className="mt-0.5 block"
          aria-hidden="true"
        >
          <path d={NAME_CHEVRON} fill="#BFBFBF" />
        </svg>
      </div>
      <div
        aria-hidden="true"
        className="pointer-events-none absolute inset-x-0 top-full"
        style={{
          height: FADE_H,
          background:
            "linear-gradient(to bottom, #fff 0%, rgba(255,255,255,0.92) 35%, rgba(255,255,255,0.65) 62%, rgba(255,255,255,0.25) 84%, rgba(255,255,255,0) 100%)",
        }}
      />
    </div>
  );
}

/** Five rounded bars, tallest in the middle, 4.4pt apart. */
const WAVE_BARS = [
  { x: 0, h: 4.6 },
  { x: 4.4, h: 9.2 },
  { x: 8.8, h: 17.6 },
  { x: 13.2, h: 9.2 },
  { x: 17.6, h: 4.6 },
];

function Waveform() {
  return (
    <svg width="20" height="18" viewBox="0 0 20 18" aria-hidden="true">
      {WAVE_BARS.map(({ x, h }) => (
        <rect
          key={x}
          x={x}
          y={(18 - h) / 2}
          width="2"
          height={h}
          rx="1"
          fill={IOS26_PLACEHOLDER}
        />
      ))}
    </svg>
  );
}

const CONTROL = 45;

/** The floating composer: a glass plus button and a glass message field with the dictation glyph. */
export function IMessageGlassComposer({
  value,
  onChange,
  onKeyDown,
}: {
  value: string;
  onChange: (value: string) => void;
  onKeyDown: React.KeyboardEventHandler<HTMLInputElement>;
}) {
  return (
    <div
      className="flex shrink-0 items-center pt-2 pb-3"
      style={{ gap: 19, paddingLeft: 25, paddingRight: 24 }}
    >
      <div
        className="flex shrink-0 items-center justify-center rounded-full"
        style={{ ...GLASS, width: CONTROL, height: CONTROL }}
      >
        <svg width="17" height="17" viewBox="0 0 14 14" aria-hidden="true">
          <path
            d="M7 1v12M1 7h12"
            stroke="#000"
            strokeWidth="1.6"
            strokeLinecap="round"
          />
        </svg>
      </div>
      <div
        className="flex flex-1 items-center rounded-full pl-4"
        style={{ ...GLASS, height: CONTROL, paddingRight: 13 }}
      >
        <input
          type="text"
          aria-label="Message"
          placeholder="iMessage"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          className="chat-demo-input min-w-0 flex-1 self-stretch border-0 bg-transparent p-0 font-medium outline-none placeholder:text-[#CCCCCC]"
          style={{ fontSize: 17, color: "#000", fontFamily: "inherit" }}
        />
        <Waveform />
      </div>
    </div>
  );
}
