import type { AskCost } from "@shared/api/generated";

import { MetaChip } from "@/features/tasks/components/MetaChip";

/** What a yes pays: the price first and large, then what it is made of and the card it goes on. */
export function CostFacts({
  cost: { total, parts, paid_with, over },
}: {
  cost: AskCost;
}) {
  return (
    <div className="space-y-2">
      <p className="text-2xl leading-8 font-medium text-ink-strong tabular-nums">
        {total}
      </p>
      {parts.length > 0 && (
        <p className="text-ink-muted tabular-nums">{parts.join(" and ")}</p>
      )}
      {paid_with && <p className="text-ink-muted">{paid_with}</p>}
      {over && <MetaChip tone="warning">{over} over what you said</MetaChip>}
    </div>
  );
}
