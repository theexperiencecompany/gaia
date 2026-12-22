"use client";

import { Tooltip } from "@heroui/react";
import { GlobalIcon } from "@icons";
import type { URLResponse } from "@shared/api/generated";
import Image from "next/image";
import { memo, useRef, useState } from "react";
import tinycolor from "tinycolor2";
import { toneVariants } from "@/components/shared/tone";
import { type Tool, toolFaviconUrl } from "@/data/tools";

const FAVICON_SAMPLE_PX = 10;

/** The favicon scaled down to 10x10, so the browser does the averaging. */
function readPixels(image: HTMLImageElement): Uint8ClampedArray | null {
  const canvas = document.createElement("canvas");
  canvas.width = FAVICON_SAMPLE_PX;
  canvas.height = FAVICON_SAMPLE_PX;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  ctx.drawImage(image, 0, 0, FAVICON_SAMPLE_PX, FAVICON_SAMPLE_PX);
  return ctx.getImageData(0, 0, FAVICON_SAMPLE_PX, FAVICON_SAMPLE_PX).data;
}

/** The class that inverts a favicon in the theme it would vanish in; empty when it shows in both. */
function flipFor(data: Uint8ClampedArray | null): string {
  if (!data) return "";
  const pixelCount = data.length / 4;
  const sum = [0, 0, 0];
  let opaque = 0;
  let white = 0;
  for (let i = 0; i < data.length; i += 4) {
    const rgb = [data[i], data[i + 1], data[i + 2]];
    rgb.forEach((value, channel) => {
      sum[channel] += value;
    });
    if (data[i + 3] <= 128) continue;
    opaque += 1;
    if (Math.min(...rgb) > 200) white += 1;
  }
  const [r, g, b] = sum.map((total) => Math.round(total / pixelCount));
  if (tinycolor({ r, g, b }).getBrightness() < 30) return "flip-on-dark";
  // A white mark on transparency; a white tile is opaque to its corners.
  const isWhiteMark = white > opaque * 0.9 && opaque < pixelCount * 0.8;
  return isWhiteMark ? "flip-on-light" : "";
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
    try {
      setFaviconFlip(flipFor(readPixels(imgElement)));
    } catch {
      // CORS or other errors - skip brightness check
      setFaviconFlip("");
    }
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
          className="group flex items-center gap-3 rounded-2xl bg-zinc-900 px-4 py-3 transition-colors duration-200 hover:border-accent/50 hover:bg-zinc-800/50"
        >
          <div
            className={`relative flex h-8 w-8 items-center justify-center overflow-hidden rounded-lg ${favicon ? "" : "bg-zinc-800"}`}
          >
            {favicon ? (
              <Image
                key={favicon}
                width={100}
                height={100}
                alt={`${tool.name} favicon`}
                className={`h-6 w-6 object-contain ${faviconFlip}`}
                src={favicon}
                unoptimized
                onLoad={(e) => checkImageBrightness(e.currentTarget)}
                onError={handleFaviconError}
              />
            ) : (
              <GlobalIcon className="h-5 w-5 text-zinc-500" />
            )}
          </div>
          <span className="font-medium text-zinc-200 transition-colors group-hover:text-white">
            {tool.name}
          </span>
        </a>
      </Tooltip.Trigger>
      <Tooltip.Content
        showArrow
        className={toneVariants({
          tone: "white",
          className: "max-w-[320px] border-0 p-0 shadow-xl overflow-hidden",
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
                  unoptimized
                  onLoad={(e) => checkImageBrightness(e.currentTarget)}
                  onError={handleFaviconError}
                />
              ) : (
                <GlobalIcon className="h-5 w-5 text-zinc-400" />
              )}
              <span className="font-semibold text-white">{tool.name}</span>
            </div>

            <p className="text-sm leading-relaxed text-zinc-300">
              {tool.description}
            </p>

            <div className="mt-1 flex items-center gap-2">
              <span className="rounded-full bg-zinc-800 px-2 py-0.5 text-xs text-zinc-400">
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
