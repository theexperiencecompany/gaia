import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

const HANDLED_ITEMS = [
  {
    id: "ap-1",
    icon: "clickup",
    label: "TechCorp weekly report drafted and ready to send",
    detail: "1.5h saved",
    detailColor: "text-tag-green",
  },
  {
    id: "ap-2",
    icon: "gmail",
    label: "2 inbound leads triaged: 1 hot, 1 qualified",
    detail: "done",
    detailColor: "text-ink-faint",
  },
  {
    id: "ap-3",
    icon: "slack",
    label: "At-risk project flagged: ByteScale 3 days behind",
    detail: "flagged",
    detailColor: "text-tag-red",
  },
  {
    id: "ap-4",
    icon: "asana",
    label: "4 overdue tasks reassigned across 2 projects",
    detail: "30min saved",
    detailColor: "text-tag-green",
  },
];

const FALLBACK_ICONS: Record<string, React.ReactNode> = {
  clickup: <div className="h-3 w-3 rounded-full bg-tag-violet" />,
  asana: <div className="h-3 w-3 rounded-full bg-tag-red" />,
};

export default function AgencyProactiveCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-2xs font-medium text-ink-muted">
          Handled while you were in client calls
        </span>
        <span className="rounded-full bg-tag-green-soft px-2 py-0.5 text-3xs font-medium text-tag-green">
          ~5h saved today
        </span>
      </div>
      <div className="space-y-2.5">
        {HANDLED_ITEMS.map((item) => {
          const icon =
            getToolCategoryIcon(item.icon, {
              width: 14,
              height: 14,
              showBackground: false,
            }) ?? FALLBACK_ICONS[item.icon];

          return (
            <div key={item.id} className="flex items-center gap-2.5 text-sm">
              <div className="flex h-4 w-4 shrink-0 items-center justify-center">
                {icon}
              </div>
              <span className="flex-1 text-ink-body">{item.label}</span>
              <span className={`text-2xs ${item.detailColor}`}>
                {item.detail}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
