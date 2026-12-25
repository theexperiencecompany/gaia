"use client";

import type { AskReply } from "@shared/api/generated";
import { useState } from "react";

import { Press } from "@/components/card-kit/press";
import { ChevronDown } from "@/components/shared/icons";
import { Unfold } from "@/components/shared/Unfold";
import { cn } from "@/lib/utils";

/** Everyone one answer goes to, and how each of them asked. */
export function ReplyPeople({ replies }: { replies: AskReply[] }) {
  const [isOpen, setIsOpen] = useState(false);
  return (
    <div className="mt-3 border-t border-line pt-2">
      <Press
        aria-expanded={isOpen}
        onPress={() => setIsOpen(!isOpen)}
        className="flex h-8 w-full items-center gap-2 rounded-md text-left text-sm text-ink-muted"
      >
        Goes to {replies.length} people, each by name
        <ChevronDown
          className={cn(
            "ml-auto size-4 shrink-0 text-ink-faint transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </Press>
      <Unfold isOpen={isOpen}>
        <ul className="max-h-72 overflow-y-auto pb-1 text-sm">
          {replies.map((reply) => (
            <li key={reply.thread_id} className="flex h-8 items-center gap-2">
              <span className="max-w-2/5 shrink-0 truncate text-ink">
                {reply.name}
              </span>
              <span
                title={reply.said}
                className="min-w-0 truncate text-ink-faint"
              >
                {reply.said}
              </span>
            </li>
          ))}
        </ul>
      </Unfold>
    </div>
  );
}
