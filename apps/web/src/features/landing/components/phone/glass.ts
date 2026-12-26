import type { CSSProperties } from "react";

/** iOS 26's Liquid Glass over a chat's wallpaper: clear enough to show it, with a bright rim and a soft shadow. */
export const GLASS: CSSProperties = {
  background:
    "linear-gradient(180deg, rgba(255,255,255,0.62) 0%, rgba(255,255,255,0.4) 100%)",
  backdropFilter: "blur(14px) saturate(180%) brightness(1.06)",
  WebkitBackdropFilter: "blur(14px) saturate(180%) brightness(1.06)",
  boxShadow:
    "inset 0 1px 0.5px rgba(255,255,255,0.95), inset 0 -1px 0.5px rgba(255,255,255,0.55), inset 0 0 0 0.5px rgba(255,255,255,0.6), 0 0 0 0.5px rgba(0,0,0,0.05), 0 4px 18px rgba(0,0,0,0.09)",
};

/** The same glass on a dark chat: a lifted grey, lit along its top and bottom edges. */
export const DARK_GLASS: CSSProperties = {
  background: "rgba(255,255,255,0.128)",
  backdropFilter: "blur(14px) saturate(160%)",
  WebkitBackdropFilter: "blur(14px) saturate(160%)",
  boxShadow:
    "inset 0 0.7px 0.3px rgba(255,255,255,0.3), inset 0 -0.7px 0.3px rgba(255,255,255,0.3), inset 0 0 0 0.5px rgba(255,255,255,0.08), 0 0 0 0.7px rgba(0,0,0,0.75), 0 6px 18px rgba(0,0,0,0.18)",
};
