"use client";

import { DOCUMENT_PATH, FILE_TYPE_STYLES } from "@shared/cards/file-types";
import * as m from "motion/react-m";
import { useId } from "react";

// The document sits inside a 32x32 viewBox (x: 9.375%..90.625%, full height),
// centered horizontally. Content overlays that same region.
const DOC_LEFT = 9.375;
const DOC_WIDTH = 81.25;

interface FileTypeIconProps {
  readonly extension: string;
  readonly size?: number;
  /** Drives the hover animation from a parent (e.g. the whole file chip
   *  being hovered) instead of the icon's own hover. */
  readonly isHovered?: boolean;
}

export function FileTypeIcon({
  extension,
  size = 44,
  isHovered,
}: FileTypeIconProps) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const { from, to, Glyph } =
    FILE_TYPE_STYLES[extension.toLowerCase()] ?? FILE_TYPE_STYLES.file;
  const gradientId = `filetype-gradient-${uid}`;
  const clipId = `filetype-clip-${uid}`;
  const outlineGradientId = `filetype-outline-${uid}`;

  return (
    <m.div
      className="group/filetype relative shrink-0"
      style={{ width: size, height: size }}
      role="img"
      aria-label={`${extension.toUpperCase()} file`}
      initial="idle"
      animate={isHovered ? "hover" : "idle"}
      whileHover="hover"
    >
      <m.div
        className="pointer-events-none absolute inset-0"
        style={{ opacity: 0.5 }}
        aria-hidden="true"
        variants={{
          idle: {
            scale: 0.92,
            rotate: -10,
            x: "-17%",
            y: "3%",
          },
          hover: {
            scale: 0.92,
            rotate: -15,
            x: "-24%",
            y: "7%",
          },
        }}
        transition={{ duration: 0.2, ease: "easeOut" }}
      >
        <svg className="h-full w-full" viewBox="-3 0 32 32" aria-hidden="true">
          <path
            d={DOCUMENT_PATH}
            fill="#C7CDD6"
            fillRule="evenodd"
            transform="translate(-156 -101)"
          />
        </svg>
      </m.div>
      <m.div
        className="absolute inset-0"
        variants={{
          idle: { rotate: 9 },
          hover: { rotate: 14 },
        }}
        transition={{ duration: 0.2, ease: "easeOut" }}
      >
        <svg className="absolute inset-0 h-full w-full" viewBox="-3 0 32 32">
          <title>{`${extension.toUpperCase()} file`}</title>
          <defs>
            <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor={from} />
              <stop offset="1" stopColor={to} />
            </linearGradient>
            <linearGradient id={outlineGradientId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor={to} />
              <stop offset="1" stopColor={from} />
            </linearGradient>
            <clipPath id={clipId}>
              <path d={DOCUMENT_PATH} transform="translate(-156 -101)" />
            </clipPath>
          </defs>
          <g clipPath={`url(#${clipId})`}>
            <path
              d={DOCUMENT_PATH}
              fill={`url(#${gradientId})`}
              fillRule="evenodd"
              transform="translate(-156 -101)"
            />
            <path
              d={DOCUMENT_PATH}
              fill="none"
              stroke={`url(#${outlineGradientId})`}
              strokeWidth="1.2"
              transform="translate(-156 -101)"
            />
          </g>
        </svg>
        <div
          className="pointer-events-none absolute flex flex-col items-center"
          style={{
            left: `${DOC_LEFT}%`,
            width: `${DOC_WIDTH}%`,
            top: 0,
            height: "100%",
            padding: `${size * 0.12}px ${size * 0.01}px ${size * 0.16}px`,
          }}
        >
          <div className="flex flex-1 items-center justify-center">
            <Glyph size={Math.round(size * 0.34)} color="#FFFFFF" />
          </div>
          <div
            className="font-semibold uppercase tracking-wider text-ink-strong"
            style={{
              fontSize: Math.max(7, Math.round(size * 0.15)),
              lineHeight: 1,
            }}
          >
            {extension.toUpperCase()}
          </div>
        </div>
      </m.div>
    </m.div>
  );
}
