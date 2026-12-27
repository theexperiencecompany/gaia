import { surfaceVariants } from "@shared/cards/surface";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { WHEN_ICONS } from "@/features/tasks/components/taskIcons";
import { WHEN_COLORS } from "@/features/tasks/icons/taskIconStyle";
import type { WhenKind } from "@/features/tasks/model/taskModel.types";

/** One of each way a task can start, so what you see is also what is possible. */
const IDEAS: { kind: WhenKind; starts: string; says: string }[] = [
  {
    kind: "schedule",
    starts: "Again and again",
    says: "Every weekday at 8am, summarise my unread Gmail",
  },
  {
    kind: "at",
    starts: "Once",
    says: "Call the dentist tomorrow at 10, urgent",
  },
  {
    kind: "event",
    starts: "When mail comes",
    says: "Whenever I get an email from my landlord, add it to Notion",
  },
  {
    kind: "watch",
    starts: "When a price drops",
    says: "Tell me when the Billy bookcase at IKEA drops under $50",
  },
];

function Idea({
  idea: { kind, starts, says },
  onPick,
}: {
  idea: (typeof IDEAS)[number];
  onPick: (says: string) => void;
}) {
  const Icon = WHEN_ICONS[kind];
  return (
    <li
      className={surfaceVariants({
        className: "relative space-y-2.5 overflow-hidden",
      })}
    >
      <GaiaButton
        aria-label={`Try: ${says}`}
        variant="row"
        inset="none"
        onPress={() => onPick(says)}
        className="absolute inset-0 h-full w-full min-w-0"
      />
      <div className="pointer-events-none relative flex items-center gap-2.5">
        <span
          className="flex size-7 shrink-0 items-center justify-center rounded-lg bg-picked-soft text-picked"
          style={{ "--picked": WHEN_COLORS[kind] }}
        >
          <Icon className="size-4" />
        </span>
        <span className="text-sm font-medium text-ink">{starts}</span>
      </div>
      <p className="pointer-events-none relative text-sm leading-5 text-pretty text-ink-muted">
        {says}
      </p>
    </li>
  );
}

/** What to say before anything is typed: a press writes it for you to change. */
export function SentenceIdeas({ onPick }: { onPick: (says: string) => void }) {
  return (
    <div className="@container space-y-2.5">
      <p className="text-sm text-ink-muted">Press one to try it</p>
      <ul className="grid grid-cols-2 gap-2 @max-sm:grid-cols-1">
        {IDEAS.map((idea) => (
          <Idea key={idea.kind} idea={idea} onPick={onPick} />
        ))}
      </ul>
    </div>
  );
}
