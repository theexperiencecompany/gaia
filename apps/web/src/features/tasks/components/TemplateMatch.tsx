"use client";

import type { TaskTemplateResponse } from "@shared/api/generated";

import { LinkButton } from "@/components/shared/LinkButton";
import { TaskIconTile } from "@/features/tasks/components/TaskIconTile";
import { DEFAULT_TASK_ICON_COLOR } from "@/features/tasks/icons/taskIconStyle";

/**
 * A published template that already does what's being typed: named once, under the
 * sentence, with the way to start from it. Writing your own stays one Enter away.
 */
export function TemplateMatch({
  template,
}: {
  template: TaskTemplateResponse;
}) {
  const { title, summary, slug, icon, icon_color } = template;
  return (
    <div className="flex items-center gap-3 rounded-xl bg-white/[0.04] p-3">
      <TaskIconTile
        icon={
          icon
            ? { name: icon, color: icon_color ?? DEFAULT_TASK_ICON_COLOR }
            : undefined
        }
        size={28}
      />
      <div className="min-w-0 flex-1">
        <p title={title} className="truncate text-sm text-zinc-100">
          {title} already does this
        </p>
        <p title={summary} className="truncate text-[13px] text-zinc-500">
          {summary}
        </p>
      </div>
      <LinkButton
        href={`/use-cases/${slug}`}
        size="sm"
        variant="default-soft"
        className="h-8 shrink-0"
      >
        Use template
      </LinkButton>
    </div>
  );
}
