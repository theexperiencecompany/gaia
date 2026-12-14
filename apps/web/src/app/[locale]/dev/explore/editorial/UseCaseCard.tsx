"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationStack } from "../../tasks/AppIcon";
import { TaskIconTile } from "../../tasks/TaskIconTile";
import { EXPLORE_PATH } from "../TemplateRow";
import type { Template } from "../templateModel";

/** An automation as a card: its icon, its name, what you get, and when it runs beside the apps it uses. */
export function UseCaseCard({ template }: { template: Template }) {
  const { title, summary, slug, integration_ids } = template.data;
  return (
    <LinkButton
      href={`${EXPLORE_PATH}/${slug}`}
      variant="card"
      shape="card"
      inset="none"
      className="h-full w-full min-w-0 text-left"
    >
      <span className="flex h-full w-full min-w-0 flex-col gap-4 p-5 whitespace-normal">
        <TaskIconTile icon={template.icon} size={36} />
        <span className="flex-1 space-y-1">
          <span className="block truncate text-[15px] font-medium text-zinc-50">
            {title}
          </span>
          <span className="line-clamp-2 text-[13px] leading-5 text-zinc-500">
            {summary}
          </span>
        </span>
        <span className="flex items-center justify-between gap-2 text-xs text-zinc-500">
          <span className="truncate">{template.when.label}</span>
          <IntegrationStack ids={integration_ids} size={16} />
        </span>
      </span>
    </LinkButton>
  );
}
