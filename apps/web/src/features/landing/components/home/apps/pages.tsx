import { cn } from "@/lib/utils";

/** How far GAIA has got with a file, from nothing to finished. */
export interface PageProps {
  step: number;
}

const PART = "transition-[opacity,translate] duration-500 ease-out";
const partOf = (isThere: boolean) =>
  cn(PART, !isThere && "translate-y-2 opacity-0");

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
        <p className="text-3xl font-semibold tracking-[-0.03em] text-ink-strong ">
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

const RECEIPTS = [
  ["2 June", "Taxi", "$24.00"],
  ["3 June", "Hotel, 2 nights", "$318.00"],
  ["3 June", "Dinner for four", "$146.50"],
  ["4 June", "Train", "$39.00"],
] as const;
const ROW = "grid h-10 grid-cols-[5.5rem_1fr_auto] items-center";

/** A pile of photos, now rows that add up. */
export function Receipts({ step }: Readonly<PageProps>) {
  return (
    <div className="p-5">
      <p className={cn(ROW, "text-sm text-ink-muted")}>
        <span>Day</span>
        <span>What for</span>
        <span>Paid</span>
      </p>
      {RECEIPTS.map(([day, what, paid], place) => (
        <p
          key={what}
          className={cn(
            ROW,
            "border-t border-line text-ink",
            partOf(step * 2 > place),
          )}
          style={{ transitionDelay: place % 2 ? "350ms" : undefined }}
        >
          <span className="text-ink-muted">{day}</span>
          <span className="truncate">{what}</span>
          <span className="tabular-nums">{paid}</span>
        </p>
      ))}
      <p
        className={cn(
          ROW,
          "border-t border-line-strong font-semibold text-ink-strong",
          partOf(step > 3),
        )}
      >
        <span>Total</span>
        <span />
        <span className="tabular-nums">$527.50</span>
      </p>
    </div>
  );
}
