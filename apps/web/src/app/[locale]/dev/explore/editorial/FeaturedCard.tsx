"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { IntegrationStack } from "../../tasks/AppIcon";
import { TaskIconTile } from "../../tasks/TaskIconTile";
import { WhenChip } from "../../tasks/WhenChip";
import { EXPLORE_PATH } from "../TemplateRow";
import type { Template } from "../templateModel";

/** The one use-case Explore opens on: large, with the single action that starts it. */
export function FeaturedCard({ template }: { template: Template }) {
  const { title, summary, slug, integration_ids } = template.data;
  return (
    <section
      aria-label={`Featured: ${title}`}
      className="flex flex-col gap-5 rounded-3xl bg-zinc-900 p-6 sm:flex-row sm:items-end sm:justify-between"
    >
      <div className="min-w-0 space-y-3">
        <p className="text-xs font-medium tracking-wide text-accent uppercase">
          Featured
        </p>
        <div className="flex items-center gap-3">
          <TaskIconTile icon={template.icon} size={36} />
          <h2 className="text-2xl font-semibold tracking-[-0.02em] text-white">
            {title}
          </h2>
        </div>
        <p className="max-w-lg text-[15px] leading-6 text-zinc-400">
          {summary}
        </p>
        <div className="flex items-center gap-3">
          <WhenChip when={template.when} />
          <IntegrationStack ids={integration_ids} size={18} />
        </div>
      </div>
      <LinkButton
        href={`${EXPLORE_PATH}/${slug}`}
        variant="primary"
        className="h-10 shrink-0 px-5 font-medium"
      >
        Use it
      </LinkButton>
    </section>
  );
}
