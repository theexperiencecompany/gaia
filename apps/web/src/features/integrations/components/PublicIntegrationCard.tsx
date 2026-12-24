"use client";

import { Skeleton, Tooltip } from "@heroui/react";
import {
  CheckmarkBadge01Icon,
  DateTimeIcon,
  GitForkIcon,
  UserCircle02Icon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { formatDistanceToNow } from "date-fns";
import Image from "next/image";
import Link from "next/link";
import { marketplacePath } from "@/features/integrations/lib/marketplaceSlug";
import { isPrivateBlobUrl } from "@/lib/privateBlob";
import type { CommunityIntegration } from "../types";
import { IntegrationIcon } from "./IntegrationIcon";

function formatCloneCount(count: number): string {
  if (count >= 1000) {
    return `${(count / 1000).toFixed(1)}k`;
  }
  return count.toString();
}

function getCategoryLabel(category: string): string {
  return category.charAt(0).toUpperCase() + category.slice(1).toLowerCase();
}

interface PublicIntegrationCardProps {
  integration: CommunityIntegration;
}

export const PublicIntegrationCard: React.FC<PublicIntegrationCardProps> = ({
  integration,
}) => {
  return (
    <Link href={marketplacePath(integration.slug)}>
      <div
        className={surfaceVariants({
          className:
            "group relative flex h-full min-h-fit w-full flex-col gap-3 outline-1 outline-line transition-colors select-none cursor-pointer hover:bg-card-hover",
        })}
      >
        <div className="flex items-start gap-3">
          <div className="flex h-10 w-10 aspect-square shrink-0 items-center justify-center rounded-xl p-0">
            <IntegrationIcon
              integrationId={integration.integrationId}
              iconUrl={integration.iconUrl}
              size={28}
            />
          </div>

          {/* Title + Category */}
          <div className="flex flex-1 flex-col min-w-0">
            <h3 className="text-base font-semibold text-ink truncate">
              {integration.name}
            </h3>
            <span className="text-xs text-ink-faint">
              {getCategoryLabel(integration.category)}
            </span>
          </div>
        </div>

        <p className="line-clamp-2 text-sm text-ink-muted leading-relaxed">
          {integration.description}
        </p>

        <div className="mt-auto flex items-center justify-between pt-1">
          {integration.source === "platform" ? (
            <Tooltip>
              <Tooltip.Trigger className="flex items-center gap-1.5">
                <div className="flex h-7 w-7 items-center justify-center overflow-hidden rounded-full bg-tint p-0.5">
                  <Image
                    src="/brand/gaia_logo.svg"
                    alt="GAIA"
                    width={100}
                    height={100}
                    className="object-contain"
                  />
                </div>
                <span className="truncate text-xs text-ink-muted">
                  GAIA Team
                </span>
                <CheckmarkBadge01Icon
                  width={15}
                  height={15}
                  className="shrink-0 text-accent"
                />
              </Tooltip.Trigger>
              <Tooltip.Content placement="top">
                Built and maintained by the GAIA team
              </Tooltip.Content>
            </Tooltip>
          ) : (
            <div className="flex items-center gap-2">
              <div className="flex h-6 w-6 items-center justify-center rounded-full overflow-hidden p-0">
                {integration.creator?.picture ? (
                  <Image
                    src={integration.creator.picture}
                    alt={integration.creator.name ?? "Creator"}
                    width={100}
                    height={100}
                    unoptimized={isPrivateBlobUrl(integration.creator.picture)}
                    className="rounded-full object-cover"
                  />
                ) : (
                  <UserCircle02Icon className="text-ink-faint" />
                )}
              </div>
              <span className="text-xs text-ink-faint truncate max-w-40">
                {integration.creator?.name ?? "Community"}
              </span>
            </div>
          )}

          {/* Stats */}
          <div className="flex items-center gap-4 text-xs text-ink-faint">
            {integration.source !== "platform" && (
              <div className="flex items-center gap-1">
                <GitForkIcon width={18} height={18} />
                <span>{formatCloneCount(integration.cloneCount)}</span>
              </div>
            )}
            {integration.publishedAt && (
              <div className="flex items-center gap-1">
                <DateTimeIcon width={18} height={18} />
                <span>
                  {formatDistanceToNow(new Date(integration.publishedAt), {
                    addSuffix: false,
                  })}{" "}
                  ago
                </span>
              </div>
            )}
          </div>
        </div>
      </div>
    </Link>
  );
};

// Skeleton component for loading state
const PublicIntegrationCardSkeleton: React.FC = () => {
  return (
    <div
      className={surfaceVariants({
        className:
          "relative flex h-full min-h-fit w-full flex-col gap-3 outline-1 outline-line",
      })}
    >
      <div className="flex items-start gap-3">
        <Skeleton className="h-10 w-10 shrink-0 rounded-xl" />
        <div className="flex flex-1 flex-col gap-2 min-w-0">
          <Skeleton className="h-5 w-3/4 rounded-lg" />
          <Skeleton className="h-3 w-1/3 rounded-lg" />
        </div>
      </div>

      <div className="flex flex-col gap-2">
        <Skeleton className="h-4 w-full rounded-lg" />
        <Skeleton className="h-4 w-4/5 rounded-lg" />
      </div>

      <div className="mt-auto flex items-center justify-between pt-1">
        <div className="flex items-center gap-2">
          <Skeleton className="h-6 w-6 rounded-full" />
          <Skeleton className="h-3 w-20 rounded-lg" />
        </div>
        <div className="flex items-center gap-4">
          <Skeleton className="h-3 w-12 rounded-lg" />
          <Skeleton className="h-3 w-16 rounded-lg" />
        </div>
      </div>
    </div>
  );
};

// Grid of skeleton cards for loading state
export const PublicIntegrationCardSkeletonGrid: React.FC<{
  count?: number;
}> = ({ count = 6 }) => {
  return (
    <>
      {Array.from({ length: count }).map((_, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: skeleton placeholders
        <PublicIntegrationCardSkeleton key={i} />
      ))}
    </>
  );
};
