import { surfaceVariants } from "@shared/cards/surface";

const TIMELINE_ITEMS = [
  {
    id: "inc-1",
    time: "14:32",
    text: "Sentry: 847 errors/min spike (5× normal)",
    dotColor: "bg-danger",
  },
  {
    id: "inc-2",
    time: "14:33",
    text: "GAIA: Linked to deploy abc1234 (feat/payments-stripe, merged 14:28)",
    dotColor: "bg-accent",
  },
  {
    id: "inc-3",
    time: "14:34",
    text: "GAIA: Alerted #oncall and @alex-m (commit author)",
    dotColor: "bg-accent",
  },
  {
    id: "inc-4",
    time: "14:35",
    text: "GitHub: Rollback PR #225 auto-drafted",
    dotColor: "bg-ink-faint",
  },
];

export default function IncidentCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-2xs font-medium text-ink-body">
          P1 Incident: /api/payments/webhook
        </span>
        <span className="rounded-full bg-danger-soft px-2 py-0.5 text-3xs font-medium text-danger">
          Active
        </span>
      </div>
      <div className="space-y-2.5">
        {TIMELINE_ITEMS.map((item) => (
          <div key={item.id} className="flex items-start gap-2.5">
            <div className="mt-1.5 flex shrink-0 flex-col items-center">
              <div className={`h-2 w-2 rounded-full ${item.dotColor}`} />
            </div>
            <div className="flex items-baseline gap-2">
              <span className="shrink-0 font-mono text-2xs text-ink-faint">
                {item.time}
              </span>
              <span className="text-xs text-ink-body">{item.text}</span>
            </div>
          </div>
        ))}
      </div>
      <div className="mt-3 border-t border-line-strong pt-3">
        <span className="text-xs font-medium text-accent">
          Rollback PR ready: 1 click to merge
        </span>
      </div>
    </div>
  );
}
