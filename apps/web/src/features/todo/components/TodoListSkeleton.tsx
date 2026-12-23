import { Skeleton } from "@/components/ui/skeleton";

function TodoItemSkeleton() {
  return (
    <div className="w-full p-2 pl-3 pt-6">
      <div className="flex items-start gap-3">
        {/* Checkbox */}
        <Skeleton className="mt-1 h-5 w-5 rounded-full bg-zinc-700" />
        {/* Content */}
        <div className="min-w-0 flex-1">
          <Skeleton className="h-5 w-3/5 bg-zinc-700" />
          <Skeleton className="mt-2 h-3 w-2/5 bg-zinc-700" />
          <div className="mt-3 flex flex-wrap items-center gap-1">
            <Skeleton className="h-6 w-24 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-20 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-16 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-28 rounded-lg bg-zinc-700" />
            <Skeleton className="h-6 w-14 rounded-lg bg-zinc-700" />
          </div>
        </div>
        {/* Workflow category icons — matches real 22x22 in min-w-7 containers */}
        <div className="flex min-h-8 items-center -space-x-1.5 self-center">
          <div
            className="relative flex min-w-7 items-center justify-center"
            style={{ rotate: "8deg" }}
          >
            <Skeleton className="h-[22px] w-[22px] rounded-md bg-zinc-700" />
          </div>
          <div
            className="relative flex min-w-7 items-center justify-center"
            style={{ rotate: "-8deg" }}
          >
            <Skeleton className="h-[22px] w-[22px] rounded-md bg-zinc-700" />
          </div>
          <div
            className="relative flex min-w-7 items-center justify-center"
            style={{ rotate: "8deg" }}
          >
            <Skeleton className="h-[22px] w-[22px] rounded-md bg-zinc-700" />
          </div>
        </div>
      </div>
    </div>
  );
}

const SKELETON_KEYS = ["sk-1", "sk-2", "sk-3", "sk-4", "sk-5", "sk-6"];

/** The task list while its first load, or the route itself, is on the way. */
export function TodoListSkeleton() {
  return (
    <div className="flex h-full w-full flex-col">
      <div className="w-full flex-1 overflow-y-auto px-4">
        <div className="flex w-full justify-center">
          <div className="w-full">
            {SKELETON_KEYS.map((key) => (
              <TodoItemSkeleton key={key} />
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
