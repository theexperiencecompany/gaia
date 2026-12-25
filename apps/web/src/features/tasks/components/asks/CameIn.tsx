"use client";

import type { AskMail } from "@shared/api/generated";
import { format, isToday, parseISO } from "date-fns";
import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { Unfold } from "@/features/tasks/components/asks/Unfold";
import { cn } from "@/lib/utils";

const sentAt = (iso: string) => {
  const at = parseISO(iso);
  return format(at, isToday(at) ? "h:mm a" : "MMM d");
};

/** What came in, as one line in their own words; the whole mail is one press away. */
export function CameIn({ mail, app }: { mail: AskMail; app: string }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <div className="flex gap-4">
      <AppMark id={app} size={36} />
      <div className="min-w-0 flex-1">
        <GaiaButton
          aria-expanded={isOpen}
          variant="text"
          inset="none"
          fullWidth
          onPress={() => setIsOpen(!isOpen)}
          className="h-9 justify-start gap-2 text-base font-normal"
        >
          <span className="shrink-0 font-medium text-ink">
            {mail.from_name}
          </span>
          <span
            dir="auto"
            title={mail.said}
            className="truncate text-ink-muted"
          >
            “{mail.said}”
          </span>
          <ChevronDown
            className={cn(
              "size-4 shrink-0 text-ink-faint transition-transform",
              isOpen && "rotate-180",
            )}
          />
          {mail.at && (
            <span className="ml-auto shrink-0 pl-3 text-sm text-ink-faint">
              {sentAt(mail.at)}
            </span>
          )}
        </GaiaButton>
        <Unfold isOpen={isOpen}>
          <p
            dir="auto"
            className="whitespace-pre-line pt-1 pb-3 text-base leading-6 text-ink-body [overflow-wrap:anywhere]"
          >
            {mail.body}
          </p>
        </Unfold>
      </div>
    </div>
  );
}
