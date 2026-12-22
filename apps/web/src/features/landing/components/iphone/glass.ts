/** The iOS 26 Liquid Glass look the iMessage, WhatsApp and Telegram skins share. */

import type React from "react";

export const IOS26_BLUE = "#0088FF";
export const IOS26_RECEIVED = "#E9E9EB";
export const IOS26_ICON = "#404040";
export const IOS26_PLACEHOLDER = "#CCCCCC";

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

/** How far the droplet hangs below its bubble; the next bubble leaves room for it. */
export const DROPLET_DROP = 6;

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
