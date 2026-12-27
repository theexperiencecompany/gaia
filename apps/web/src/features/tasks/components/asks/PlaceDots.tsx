import { cn } from "@/lib/utils";

/** More dots than this are too many to take in, so a line fills up instead. */
const DOTS_MAX = 12;

/** A line filled as far as things are done. */
export function Filled({ done, of }: { done: number; of: number }) {
  return (
    <span
      aria-hidden
      className="block h-1.5 w-28 overflow-hidden rounded-full bg-control"
    >
      <span
        className="block h-full rounded-full bg-accent transition-[width] duration-300 ease-out"
        style={{ width: `${(done / of) * 100}%` }}
      />
    </span>
  );
}

/** Which one of several you are on: a dot for each, or how far along a line you are when they are many. */
export function PlaceDots({ at, of }: { at: number; of: number }) {
  return (
    <span className="flex items-center gap-3">
      <span aria-hidden className="flex items-center gap-1.5">
        {of > DOTS_MAX ? (
          <Filled done={at} of={of} />
        ) : (
          Array.from({ length: of }, (_, place) => place + 1).map((place) => (
            <span
              key={place}
              className={cn(
                "h-1.5 rounded-full transition-[width,background-color] duration-300 ease-out",
                place === at ? "w-5 bg-accent" : "w-1.5 bg-control-hover",
              )}
            />
          ))
        )}
      </span>
      <span className="text-sm tabular-nums text-ink-muted">
        {at} of {of}
      </span>
    </span>
  );
}
