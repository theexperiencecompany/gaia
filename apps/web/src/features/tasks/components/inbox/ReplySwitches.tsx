"use client";

import { Switch } from "@heroui/react";
import { surfaceVariants } from "@shared/cards/surface";

import { SectionTitle } from "@/features/tasks/components/SectionTitle";
import { useReplyHabits } from "@/features/tasks/hooks/useReplyHabits";
import { habitWords } from "@/features/tasks/model/inboxModel";

/** The kinds of reply GAIA may send without asking. It never does with one that agrees to something. */
export function ReplySwitches() {
  const { habits, decide } = useReplyHabits();
  if (habits.length === 0) return null;
  return (
    <section>
      <SectionTitle>Send without asking me</SectionTitle>
      <ul
        className={surfaceVariants({
          pad: "none",
          className: "mt-2 divide-y divide-line px-4",
        })}
      >
        {habits.map(({ kind, is_auto, auto_sent }) => {
          const words = habitWords(kind);
          if (!words) return null;
          return (
            <li key={kind} className="flex items-center gap-3 py-3 text-sm">
              <span className="min-w-0 flex-1">
                <span className="block text-ink">{words.title}</span>
                <span className="block text-ink-muted">
                  {auto_sent > 0
                    ? `${words.about}. ${auto_sent} sent`
                    : words.about}
                </span>
              </span>
              <Switch
                size="sm"
                aria-label={words.title}
                isSelected={is_auto}
                onChange={(isOn) => void decide(kind, isOn)}
              >
                <Switch.Control>
                  <Switch.Thumb />
                </Switch.Control>
              </Switch>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
