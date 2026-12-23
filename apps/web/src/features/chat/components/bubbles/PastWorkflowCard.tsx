import { Clock01Icon } from "@icons";

/** A workflow an old message carried, as it was then: workflows are tasks now, so it only says what it was. */
export function PastWorkflowCard({
  title,
  description,
}: {
  title: string;
  description?: string | null;
}) {
  return (
    <div className="flex w-80 max-w-full items-start gap-3 rounded-2xl bg-zinc-800 p-4 text-left">
      <Clock01Icon className="mt-0.5 size-4 shrink-0 text-zinc-500" />
      <div className="min-w-0">
        <p title={title} className="line-clamp-2 text-sm text-zinc-100">
          {title}
        </p>
        {description && (
          <p
            title={description}
            className="mt-0.5 line-clamp-2 text-xs text-zinc-500"
          >
            {description}
          </p>
        )}
      </div>
    </div>
  );
}
