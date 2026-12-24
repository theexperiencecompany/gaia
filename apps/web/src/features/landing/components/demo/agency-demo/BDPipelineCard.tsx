import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const PIPELINE_ITEMS = [
  {
    id: "bd-1",
    company: "HealthTech Co",
    value: "$8,400/mo",
    hot: true,
    sub: "Inbound: website redesign + SEO",
    info: "Last contact: Today",
    infoColor: "text-accent",
  },
  {
    id: "bd-2",
    company: "Finova",
    value: "$5,200/mo",
    hot: false,
    sub: "Referral from DataFlow · Discovery call pending",
    info: "Last contact: 2 days ago",
    infoColor: "text-ink-faint",
  },
  {
    id: "bd-3",
    company: "CloudOps Inc",
    value: "$12,000 project",
    hot: false,
    sub: "RFP received · deadline Friday",
    info: "GAIA drafted proposal outline",
    infoColor: "text-accent",
  },
  {
    id: "bd-4",
    company: "Momentum 2.0",
    value: "$3,600/mo retainer",
    hot: false,
    sub: "Existing client → upsell opportunity",
    info: "Follow-up due",
    infoColor: "text-warning",
  },
];

export default function BDPipelineCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-1 flex items-center gap-2">
        {getToolCategoryIcon("hubspot", {
          width: 14,
          height: 14,
          showBackground: false,
        })}
        <span className="text-sm font-medium text-ink">BD Pipeline</span>
      </div>
      <p className="mb-3 text-2xs text-ink-faint">
        4 active opportunities · 2 new this week
      </p>

      <div className="space-y-2">
        {PIPELINE_ITEMS.map((item) => (
          <div
            key={item.id}
            className={surfaceVariants({ tone: "inset", size: "sm" })}
          >
            <div className="flex items-center justify-between">
              <span className="text-sm font-medium text-ink">
                {item.company}: {item.value}
              </span>
              {item.hot && (
                <span className="rounded-full bg-success-soft px-1.5 py-0.5 text-3xs text-success">
                  Hot
                </span>
              )}
            </div>
            <p className="mt-1 text-xs text-ink-faint">{item.sub}</p>
            <p className={`mt-1 text-xs ${item.infoColor}`}>{item.info}</p>
          </div>
        ))}
      </div>

      <div className="mt-3 border-t border-line pt-3">
        <p className="text-2xs text-ink-faint">
          2 proposals due this week · $29,200 in qualified pipeline
        </p>
      </div>
    </div>
  );
}
