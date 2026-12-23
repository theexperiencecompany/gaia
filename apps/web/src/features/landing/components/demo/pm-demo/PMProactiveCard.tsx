import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const HANDLED_ITEMS = [
  {
    id: "pm-pro-1",
    icon: "linear",
    label: "Sprint progress report drafted for Monday",
    detail: "45min saved",
    detailVariant: "saved",
  },
  {
    id: "pm-pro-2",
    icon: "slack",
    label: "4 feature requests captured and triaged",
    detail: "done",
    detailVariant: "done",
  },
  {
    id: "pm-pro-3",
    icon: "github",
    label: "2 deployments tracked + release notes drafted",
    detail: "done",
    detailVariant: "done",
  },
  {
    id: "pm-pro-4",
    icon: "notion",
    label: "Roadmap doc synced with latest Linear milestones",
    detail: "20min saved",
    detailVariant: "saved",
  },
];

export default function PMProactiveCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-2xs font-medium text-ink-muted">
          Handled while you were in product reviews
        </span>
        <span className="rounded-full bg-success-soft px-2 py-0.5 text-3xs font-medium text-success">
          ~3h saved today
        </span>
      </div>
      <div className="space-y-2.5">
        {HANDLED_ITEMS.map((item) => (
          <div key={item.id} className="flex items-center gap-2.5 text-sm">
            <div className="flex h-4 w-4 shrink-0 items-center justify-center">
              {getToolCategoryIcon(item.icon, {
                width: 14,
                height: 14,
                showBackground: false,
              })}
            </div>
            <span className="flex-1 text-ink-body">{item.label}</span>
            <span
              className={`text-2xs ${item.detailVariant === "saved" ? "text-success" : "text-ink-faint"}`}
            >
              {item.detail}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
}
