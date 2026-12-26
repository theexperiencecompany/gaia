import {
  type PageProps,
  partOf,
} from "@/features/landing/components/home/apps/fileSteps";
import { cn } from "@/lib/utils";

const SPENDING = [
  { on: "People", thousands: 41.2 },
  { on: "Software", thousands: 18.3 },
  { on: "Travel", thousands: 12.1 },
  { on: "Ads", thousands: 8.9 },
  { on: "Office", thousands: 5.7 },
] as const;
const TALLEST = SPENDING[0].thousands;

/** Thousands of rows, read and turned into one picture. */
export function Spending({ step }: Readonly<PageProps>) {
  return (
    <div className="flex h-full flex-col p-5">
      <p
        className={cn(
          "text-lg font-semibold text-ink-strong",
          partOf(step > 0),
        )}
      >
        $86,200 this year, most of it on people
      </p>
      <ul className="mt-4 flex flex-1 items-end gap-3">
        {SPENDING.map(({ on, thousands }, place) => (
          <li
            key={on}
            className="flex h-full flex-1 flex-col justify-end text-center text-sm text-ink-muted"
          >
            <span className={cn("mb-1.5 text-ink", partOf(step > 2))}>
              ${thousands}k
            </span>
            <span
              className={cn(
                "rounded-lg transition-[height] duration-700 ease-out",
                place === 0 ? "bg-accent" : "bg-inset",
              )}
              style={{
                height: step > 1 ? `${(thousands / TALLEST) * 72}%` : "0%",
                transitionDelay: `${place * 70}ms`,
              }}
            />
            <span className={cn("mt-2", partOf(step > 0))}>{on}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}
