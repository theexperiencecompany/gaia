"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import type { AppEntry } from "../explore/myApps";
import { MetaChip } from "../tasks/MetaChip";
import { isByGaia, MARKETPLACE_PATH } from "./appModel";

/** Who made an app, when it wasn't GAIA: you, or the community member who published it. */
function Maker({ entry }: { entry: AppEntry }) {
  if (isByGaia(entry.app)) return null;
  if (entry.isMine)
    return (
      <span className="shrink-0 text-[13px] text-zinc-500">
        {entry.isPrivate ? "Built by you, private" : "Built by you"}
      </span>
    );
  return (
    <span className="flex min-w-0 items-center gap-2">
      <MetaChip>Community</MetaChip>
      {entry.app.creator?.name && (
        <span className="truncate text-[13px] text-zinc-500">
          by {entry.app.creator.name}
        </span>
      )}
    </span>
  );
}

/** How the app stands for you, only when it says something: connected, or needing you. */
export function AppStatusLabel({ entry }: { entry: AppEntry }) {
  if (entry.status === "connected")
    return <span className="text-[13px] text-zinc-500">Connected</span>;
  if (entry.status === "expired")
    return <MetaChip tone="warning">Sign in again</MetaChip>;
  if (entry.status === "pending")
    return <MetaChip tone="warning">Finish setup</MetaChip>;
  return null;
}

/** An app in a list: its logo, its name and maker, one line of what it is, and how it stands for you. */
export function AppRow({ entry }: { entry: AppEntry }) {
  const { app } = entry;
  return (
    <li className="relative">
      <LinkButton
        href={`${MARKETPLACE_PATH}/${app.slug}`}
        aria-label={app.name}
        variant="row"
        shape="md"
        inset="none"
        className="absolute inset-0 h-full w-full min-w-0"
      />
      <div className="pointer-events-none relative flex gap-3.5 px-2 py-2.5">
        <span className="flex size-7 shrink-0 -translate-y-0.5 items-center justify-center">
          <IntegrationIcon
            integrationId={app.integrationId}
            iconUrl={app.iconUrl}
            category={app.category}
            size={24}
          />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex min-h-7 min-w-0 items-center gap-2">
            <p className="truncate text-[15px] leading-6 text-zinc-100">
              {app.name}
            </p>
            <Maker entry={entry} />
          </div>
          <p className="text-[13px] leading-5 text-zinc-500 sm:line-clamp-2">
            {app.description}
          </p>
        </div>
        <span className="flex h-7 shrink-0 items-center">
          <AppStatusLabel entry={entry} />
        </span>
      </div>
    </li>
  );
}
