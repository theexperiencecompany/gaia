import {
  type PageProps,
  partOf,
} from "@/features/landing/components/home/apps/fileSteps";
import { cn } from "@/lib/utils";

const SLIDE = "flex flex-col justify-between rounded-2xl p-4";
const ORDERS = [38, 46, 55, 70, 88] as const;

/** Four slides, made one by one. */
export function Slides({ step }: Readonly<PageProps>) {
  return (
    <div className="grid h-full grid-cols-2 grid-rows-2 gap-2.5 p-5">
      <div
        className={cn(SLIDE, "bg-contrast text-on-contrast", partOf(step > 0))}
      >
        <p className="text-xs opacity-60">Monday</p>
        <p className="text-base leading-tight font-semibold sm:text-lg">
          How autumn went
        </p>
      </div>
      <div className={cn(SLIDE, "bg-panel", partOf(step > 1))}>
        <p className="text-xs text-ink-muted">Sold since September</p>
        <p className="text-3xl font-semibold tracking-tight text-ink-strong ">
          $214k
        </p>
      </div>
      <div className={cn(SLIDE, "bg-panel", partOf(step > 2))}>
        <p className="text-xs text-ink-muted">People who came back</p>
        <p className="flex h-1/2 items-end gap-1.5">
          {ORDERS.map((height) => (
            <span
              key={height}
              className="flex-1 rounded-sm bg-accent"
              style={{ height: `${height}%` }}
            />
          ))}
        </p>
      </div>
      <div
        className={cn(
          SLIDE,
          "bg-accent text-accent-foreground",
          partOf(step > 3),
        )}
      >
        <p className="text-xs opacity-60">Next</p>
        <p className="text-base leading-tight font-semibold sm:text-lg">
          A second shop, by spring
        </p>
      </div>
    </div>
  );
}
