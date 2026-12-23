"use client";

import { Tooltip } from "@heroui/react";
import type { TaskTemplateResponse } from "@shared/api/generated";
import type { ImageProps } from "next/image";
import { SiteLink } from "@/components/seo/SiteLink";
import { overlayVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { TEMPLATE_CARD_ICON_SIZE } from "@/features/tasks/icons/taskIconStyle";
import { AuthorPicture } from "@/features/use-cases/components/TemplateAuthorLine";
import { useCopyTemplate } from "@/features/use-cases/hooks/useCopyTemplate";
import TemplateIcons from "@/features/use-cases/icons/TemplateIcons";
import { authorOf } from "@/features/use-cases/utils/templateAuthor";
import { cn } from "@/lib/utils";

/** The most app icons a card shows before the rest become a count. */
const MAX_ICONS = 3;

/** A template in a grid: its icon or its apps, what it does, and the way to a copy. The whole card opens its page. */
export default function TemplateCard({
  template,
  isBlurred = false,
  isSummaryHidden = false,
  imageLoading,
}: {
  template: TaskTemplateResponse;
  /** Lets the wallpaper behind the grid through. */
  isBlurred?: boolean;
  /** The summary waits in a tooltip, where a row of cards has no room for it. */
  isSummaryHidden?: boolean;
  /** Eager for a card in the first viewport. */
  imageLoading?: ImageProps["loading"];
}) {
  const { isCopying, copy } = useCopyTemplate();
  const { title, summary, slug, author } = template;
  const card = (
    <div
      className={cn(
        "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 rounded-3xl p-4 outline-1 transition-all select-none hover:bg-zinc-700/50",
        isBlurred
          ? "bg-zinc-800/40 outline-zinc-800/50 backdrop-blur-lg"
          : "bg-zinc-800 outline-zinc-800/70",
      )}
    >
      <SiteLink
        href={`/use-cases/${slug}`}
        aria-label={title}
        className="absolute inset-0 z-[1] rounded-3xl"
      />
      <TemplateIcons
        steps={template.apps.map((app) => ({ category: app.id }))}
        icon={template.icon}
        iconColor={template.icon_color}
        iconSize={TEMPLATE_CARD_ICON_SIZE}
        maxIcons={MAX_ICONS}
        loading={imageLoading}
      />

      <div>
        <h3 title={title} className="line-clamp-2 text-lg font-medium">
          {title}
        </h3>
        {!isSummaryHidden && (
          <p
            title={summary}
            className="mt-1 line-clamp-2 min-h-8 text-xs text-zinc-500"
          >
            {summary}
          </p>
        )}
      </div>

      <div className="mt-auto flex items-center justify-between gap-2 pt-1">
        {/* A byline credits someone else; one of GAIA's own needs none. */}
        {author ? (
          <span className="flex min-w-0 items-center gap-1.5">
            <AuthorPicture author={authorOf(template)} loading={imageLoading} />
            <span
              title={author.name}
              className="truncate text-xs text-zinc-400"
            >
              {author.name}
            </span>
          </span>
        ) : (
          <span />
        )}
        <GaiaButton
          size="sm"
          shape="md"
          variant="primary"
          className="relative z-[2] font-medium"
          isPending={isCopying}
          onPress={() => void copy(slug)}
        >
          Create
        </GaiaButton>
      </div>
    </div>
  );
  if (!isSummaryHidden) return card;
  return (
    <Tooltip delay={200} closeDelay={0}>
      <Tooltip.Trigger className="block w-full">{card}</Tooltip.Trigger>
      <Tooltip.Content
        placement="top"
        showArrow
        className={overlayVariants({
          surface: "raised",
          className: "max-w-xs",
        })}
      >
        <div className="p-2">{summary}</div>
      </Tooltip.Content>
    </Tooltip>
  );
}
