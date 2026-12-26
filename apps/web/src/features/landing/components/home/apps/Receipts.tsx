import {
  type PageProps,
  partOf,
} from "@/features/landing/components/home/apps/fileSteps";
import { cn } from "@/lib/utils";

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
