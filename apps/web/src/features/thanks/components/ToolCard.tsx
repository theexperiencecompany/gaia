"use client";

import { Tooltip } from "@heroui/react";
import { GlobalIcon } from "@icons";
import type { URLResponse } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { toneVariants } from "@shared/cards/tone";
import Image from "next/image";
import { memo, useRef, useState } from "react";
import { type Tool, toolFaviconUrl } from "@/data/tools";

const FAVICON_SAMPLE_PX = 10;
/** A tile brings its own background, so only a mark on transparency can vanish. */
const TILE_COVERAGE = 0.85;
const DARK_INK = 60;
const WHITE_INK = 200;

/**
 * The favicon scaled down to 10x10, so the browser does the averaging. Only readable because
 * next/image serves it from this origin: the favicon service sends no CORS header.
 */
function readPixels(image: HTMLImageElement): Uint8ClampedArray | null {
  const canvas = document.createElement("canvas");
  canvas.width = FAVICON_SAMPLE_PX;
  canvas.height = FAVICON_SAMPLE_PX;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(image, 0, 0, FAVICON_SAMPLE_PX, FAVICON_SAMPLE_PX);
  return ctx.getImageData(0, 0, FAVICON_SAMPLE_PX, FAVICON_SAMPLE_PX).data;
}

/** The class that inverts a one-tone mark in the theme it would vanish in; empty when it shows in both. */
export function flipFor(data: Uint8ClampedArray | null): string {
  if (!data) return "";
  const sum = [0, 0, 0];
  let ink = 0;
  for (let i = 0; i < data.length; i += 4) {
    const alpha = data[i + 3] / 255;
    ink += alpha;
    for (let channel = 0; channel < 3; channel += 1) {
      sum[channel] += data[i + channel] * alpha;
    }
  }
  const isTile = ink / (data.length / 4) > TILE_COVERAGE;
  if (ink === 0 || isTile) return "";
  const average = sum.map((total) => total / ink);
  if (Math.max(...average) < DARK_INK) return "flip-on-dark";
  if (Math.min(...average) > WHITE_INK) return "flip-on-light";
  return "";
}

interface ToolCardProps {
  tool: Tool;
  metadata?: URLResponse;
}

const ToolCard = memo(({ tool, metadata }: ToolCardProps) => {
  const elementRef = useRef<HTMLAnchorElement>(null);
  const [imageError, setImageError] = useState(false);
  const [faviconFlip, setFaviconFlip] = useState("");
  const [faviconError, setFaviconError] = useState(false);

  const checkImageBrightness = (imgElement: HTMLImageElement) => {
    setFaviconFlip(flipFor(readPixels(imgElement)));
  };

  // Never the tool's own favicon URL: the visitor's browser would call that site
  // (sentry.io is a tracking domain) on every page view.
  const favicon = faviconError ? null : toolFaviconUrl(tool.url);
  const handleFaviconError = () => setFaviconError(true);

  const websiteImage =
    metadata?.website_image && !imageError ? metadata.website_image : null;

  return (
    <Tooltip delay={0} closeDelay={0}>
      <Tooltip.Trigger className="w-full">
        <a
          ref={elementRef}
          href={tool.url}
          target="_blank"
          rel="noopener noreferrer"
          className={surfaceVariants({
            tone: "panel",
            pad: "none",
            className:
              "group flex items-center gap-3 px-4 py-3 transition-colors duration-200 hover:border-accent hover:bg-tint",
          })}
        >
          <div
            className={`relative flex h-8 w-8 items-center justify-center overflow-hidden rounded-lg ${favicon ? "" : "bg-chip"}`}
          >
            {favicon ? (
              <Image
                key={favicon}
                width={100}
                height={100}
                alt={`${tool.name} favicon`}
                className={`h-6 w-6 object-contain ${faviconFlip}`}
                src={favicon}
                onLoad={(e) => checkImageBrightness(e.currentTarget)}
                onError={handleFaviconError}
              />
            ) : (
              <GlobalIcon className="h-5 w-5 text-ink-faint" />
            )}
          </div>
          <span className="font-medium text-ink transition-colors group-hover:text-ink-strong">
            {tool.name}
          </span>
        </a>
      </Tooltip.Trigger>
      <Tooltip.Content
        showArrow
        className={toneVariants({
          tone: "strong",
          className:
            "max-w-[320px] border-0 p-0 shadow-floating overflow-hidden",
        })}
      >
        <div className="flex w-full flex-col rounded-3xl">
          {websiteImage && (
            <div className="relative aspect-video w-full overflow-hidden">
              <Image
                src={websiteImage}
                alt={`${tool.name} preview`}
                fill
                sizes="320px"
                className="object-cover"
                onError={() => setImageError(true)}
              />
            </div>
          )}
          <div className="flex flex-col gap-2 p-4">
            <div className="flex items-center gap-2">
              {favicon ? (
                <Image
                  key={favicon}
                  width={20}
                  height={20}
                  alt={`${tool.name} favicon`}
                  className={`h-5 w-5 rounded-sm ${faviconFlip}`}
                  src={favicon}
                  onLoad={(e) => checkImageBrightness(e.currentTarget)}
                  onError={handleFaviconError}
                />
              ) : (
                <GlobalIcon className="h-5 w-5 text-ink-muted" />
              )}
              <span className="font-semibold text-ink-strong">{tool.name}</span>
            </div>

            <p className="text-sm leading-relaxed text-ink-body">
              {tool.description}
            </p>

            <div className="mt-1 flex items-center gap-2">
              <span className="rounded-full bg-card px-2 py-0.5 text-xs text-ink-muted">
                {tool.category}
              </span>
            </div>

            <a
              href={tool.url}
              target="_blank"
              rel="noopener noreferrer"
              className="mt-1 truncate text-xs text-accent hover:underline"
            >
              {tool.url.replace("https://", "").replace("http://", "")}
            </a>
          </div>
        </div>
      </Tooltip.Content>
    </Tooltip>
  );
});

ToolCard.displayName = "ToolCard";

export default ToolCard;
