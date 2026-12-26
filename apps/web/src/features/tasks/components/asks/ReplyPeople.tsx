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
    <>
      <Press
        aria-expanded={isOpen}
        onPress={() => setIsOpen(!isOpen)}
        className="flex items-center gap-1.5 rounded-md text-left"
      >
        {replies.length} people, each greeted by name
        <ChevronDown
          className={cn(
            "size-4 shrink-0 text-ink-muted transition-transform",
            isOpen && "rotate-180",
          )}
        />
      </Press>
      <Unfold isOpen={isOpen}>
        <ul className="max-h-72 overflow-y-auto pt-1 text-sm">
          {replies.map((reply) => (
            <li key={reply.thread_id} className="flex h-8 items-center gap-3">
              <span
                title={reply.address}
                className="w-2/5 max-w-40 shrink-0 truncate text-ink"
              >
                {reply.name}
              </span>
              <span
                title={reply.said}
                className="min-w-0 truncate text-ink-muted"
              >
                {reply.said}
              </span>
            </li>
          ))}
        </ul>
      </Unfold>
    </>
  );
}
