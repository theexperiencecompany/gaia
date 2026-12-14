"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationStack } from "../../tasks/AppIcon";
import { TaskIconTile } from "../../tasks/TaskIconTile";
import { WhenChip } from "../../tasks/WhenChip";
import { EXPLORE_PATH } from "../TemplateRow";
import type { Template } from "../templateModel";

/** One thing GAIA can do, as a card: what you get, when it runs, and the apps it works in. */
export function UseCaseCard({ template }: { template: Template }) {
  const { title, summary, slug, integration_ids } = template.data;
  return (
    <LinkButton
      href={`${EXPLORE_PATH}/${slug}`}
      variant="sunken"
      shape="md"
      inset="none"
      className="h-auto w-full min-w-0 text-left"
    >
      <span className="flex w-full min-w-0 flex-col gap-3 p-4 whitespace-normal">
        <span className="flex items-center gap-3">
          <TaskIconTile icon={template.icon} size={28} />
          <span className="truncate text-[15px] text-zinc-100">{title}</span>
        </span>
        <span className="line-clamp-2 min-h-10 text-[13px] leading-5 text-zinc-400">
          {summary}
        </span>
        <span className="flex items-center justify-between gap-2">
          <WhenChip when={template.when} />
          {integration_ids.length > 0 ? (
            <IntegrationStack ids={integration_ids} size={16} />
          ) : null}
        </span>
      </span>
    </LinkButton>
  );
}
