import { Skeleton } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";

const WorkflowCardSkeleton = () => {
  return (
    <div
      className={surfaceVariants({
        className:
          "relative z-1 flex h-full min-h-fit w-full flex-col gap-2 outline-1 outline-line",
      })}
    >
      <div className="flex items-start justify-between">
        <div className="flex min-h-8 items-center gap-2">
          <Skeleton className="h-8 w-8 rounded-lg" />
          <Skeleton className="h-8 w-8 rounded-lg" />
          <Skeleton className="h-8 w-8 rounded-lg" />
        </div>
      </div>

      <div>
        <Skeleton className="mb-2 h-6 w-3/4 rounded-lg" />
        <Skeleton className="h-4 w-full rounded-lg" />
        <Skeleton className="mt-1 h-4 w-2/3 rounded-lg" />
      </div>

      <div className="mt-auto">
        <div className="mt-1 flex items-center justify-between gap-2">
          <div className="space-y-1">
            <Skeleton className="h-3 w-20 rounded-lg" />
            <Skeleton className="h-3 w-16 rounded-lg" />
          </div>
          <Skeleton className="h-8 w-20 rounded-lg" />
        </div>
      </div>
    </div>
  );
};

export const WorkflowListSkeleton = () => {
  return (
    <div className="grid grid-cols-1 gap-6 @md:grid-cols-2 @3xl:grid-cols-3 @5xl:grid-cols-4">
      {Array.from({ length: 8 }).map((_, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: just mapping empty skeletons
        <WorkflowCardSkeleton key={i} />
      ))}
    </div>
  );
};
