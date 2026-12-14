"use client";

import { LinkButton } from "@/components/shared/LinkButton";
import { EXPLORE_PATH } from "../explore/TemplateRow";
import type { Template } from "../explore/templateModel";
import { TaskIconTile } from "./TaskIconTile";

/**
 * A published template that already does what's being typed: named once, under the
 * sentence, with the way to start from it. Writing your own stays one Enter away.
 */
export function TemplateMatch({ template }: { template: Template }) {
  const { title, summary, slug } = template.data;
  return (
    <div className="flex items-center gap-3 rounded-xl bg-white/[0.04] p-3">
      <TaskIconTile icon={template.icon} size={28} />
      <div className="min-w-0 flex-1">
        <p className="truncate text-sm text-zinc-100">
          {title} already does this
        </p>
        <p className="truncate text-[13px] text-zinc-500">{summary}</p>
      </div>
      <LinkButton
        href={`${EXPLORE_PATH}/${slug}`}
        size="sm"
        variant="default-soft"
        className="h-8 shrink-0"
      >
        Use template
      </LinkButton>
    </div>
  );
}
