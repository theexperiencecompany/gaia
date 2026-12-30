"use client";

import { Tooltip } from "@heroui/react";
import { GlobalIcon } from "@icons";
import type { URLResponse } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { toneVariants } from "@shared/cards/tone";
import Image from "next/image";
import { memo, useRef, useState } from "react";
import { overlayVariants } from "@/components/shared/controlVariants";
import { type Tool, toolFaviconUrl } from "@/data/tools";
import { faviconFlip as flipClassOf } from "../faviconFlip";

interface ToolCardProps {
  tool: Tool;
  metadata?: URLResponse;
  /** Set for the cards in the first viewport, whose favicon is not to wait for a scroll. */
  eager?: boolean;
}

const ToolCard = memo(({ tool, metadata, eager }: ToolCardProps) => {
  const elementRef = useRef<HTMLAnchorElement>(null);
  const [imageError, setImageError] = useState(false);
  const [faviconFlip, setFaviconFlip] = useState("");
  const [faviconError, setFaviconError] = useState(false);

  const checkImageBrightness = (imgElement: HTMLImageElement) => {
    setFaviconFlip(flipClassOf(imgElement));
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
              "rounded-[1.25rem] group flex items-center gap-3 px-4 py-3 transition-colors duration-200 hover:bg-tint",
          })}
        >
          <div
            className={`relative flex h-8 w-8 items-center justify-center overflow-hidden rounded-lg ${favicon ? "" : "bg-tint"}`}
          >
            {favicon ? (
              <Image
                key={favicon}
                width={100}
                height={100}
                loading={eager ? "eager" : "lazy"}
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
        className={overlayVariants({
          inset: "none",
          className: toneVariants({
            tone: "strong",
            className: "max-w-[320px] border-0 overflow-hidden",
          }),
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
