"use client";

import { surfaceVariants } from "@shared/cards/surface";
import ChatDemo from "@/features/landing/components/demo/founders-demo/ChatDemo";
import type { ChatMessage } from "@/features/landing/components/demo/founders-demo/types";

function ReminderConfirmationCard() {
  return (
    <div className={surfaceVariants({ className: "w-fit min-w-75" })}>
      <p className="text-sm font-semibold text-ink mb-3">
        Review sales pipeline
      </p>
      <div className="space-y-2">
        <div className={surfaceVariants({ tone: "inset", size: "sm" })}>
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs text-ink-faint">Schedule</span>
              <span className="text-xs font-medium text-ink">
                Every Monday at 9:00 AM
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-xs text-ink-faint">Timezone</span>
              <span className="text-xs font-medium text-ink">
                America/New_York
              </span>
            </div>
            <div className="flex items-center justify-between">
              <span className="text-xs text-ink-faint">Next</span>
              <span className="text-xs font-medium text-ink">
                Monday, March 30 at 9:00 AM
              </span>
            </div>
          </div>
        </div>
        <div className="flex items-center gap-2 px-1 pt-1">
          <span className="text-xs font-medium text-success">
            Reminder set ✓
          </span>
        </div>
      </div>
    </div>
  );
}

const REMINDERS_MESSAGES: ChatMessage[] = [
  {
    id: "rem1",
    role: "user",
    content: "Remind me every Monday at 9am to review my sales pipeline",
  },
  {
    id: "rem2",
    role: "thinking",
    content: "",
    delay: 600,
  },
  {
    id: "rem3",
    role: "card",
    content: "",
    cardContent: <ReminderConfirmationCard />,
    delay: 800,
  },
  {
    id: "rem4",
    role: "assistant",
    content:
      "Done. I'll remind you every Monday at 9:00 AM Eastern to review your sales pipeline.",
    delay: 600,
  },
];

export default function RemindersDemo() {
  return <ChatDemo messages={REMINDERS_MESSAGES} minHeight={220} />;
}
