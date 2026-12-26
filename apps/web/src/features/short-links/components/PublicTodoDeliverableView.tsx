import { Chip } from "@heroui/react";
import { CheckmarkCircle02Icon } from "@icons";
import { EmptyState } from "@/components/shared/EmptyState";

import { shapeVariants } from "@/components/shared/shape";
import { RichContentRenderer } from "@/features/chat/components/interface/RichContentRenderer";
import type { PublicTodoDeliverable } from "@/types/features/shortLinkTypes";

export function PublicTodoDeliverableView({
  view,
}: Readonly<{
  view: PublicTodoDeliverable;
}>) {
  return (
    <article className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        {view.completed && (
          <Chip
            className={shapeVariants({ shape: "sm", className: "self-start" })}
            size="sm"
            color="success"
            variant="soft"
          >
            <CheckmarkCircle02Icon className="h-3 w-3" />
            <Chip.Label>Done</Chip.Label>
          </Chip>
        )}
        <h1 className="text-2xl font-medium text-ink-strong">{view.title}</h1>
      </div>
      {view.content ? (
        <RichContentRenderer content={view.content} className="text-base" />
      ) : (
        <EmptyState
          pose="pen"
          title="Nothing written here yet"
          description="It appears here as soon as there is something to read."
        />
      )}
    </article>
  );
}
