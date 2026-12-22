"use client";

import * as m from "motion/react-m";
import type { ReactNode } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronLeft } from "@/components/shared/icons";
import { MOTION_FADE_UP } from "@/features/onboarding/constants/motion";
import { cn } from "@/lib/utils";

const QUESTIONS = ["role", "needs", "platform"] as const;

interface DemoQuestionProps {
  /** 1-based position among the three questions. */
  number: number;
  title: string;
  hint: string;
  onBack?: () => void;
  /** The primary action under the answers; a question answered by one tap has none. */
  action?: ReactNode;
  children: ReactNode;
}

/** One demo question: progress, the ask, its answers and the next step, on one centred axis. */
export function DemoQuestion({
  number,
  title,
  hint,
  onBack,
  action,
  children,
}: DemoQuestionProps) {
  return (
    <m.section
      className="flex w-full max-w-2xl flex-col items-center text-center"
      {...MOTION_FADE_UP}
    >
      <div className="flex h-8 w-full items-center justify-center gap-3">
        <div className="w-8">
          {onBack && (
            <GaiaButton
              variant="ghost"
              size="sm"
              isIconOnly
              aria-label="Back"
              onPress={onBack}
            >
              <ChevronLeft className="size-4" />
            </GaiaButton>
          )}
        </div>
        <ol
          className="flex gap-1.5"
          aria-label={`Question ${number} of ${QUESTIONS.length}`}
        >
          {QUESTIONS.map((question, index) => (
            <li
              key={question}
              className={cn(
                "h-1 w-10 rounded-full transition-colors duration-300",
                index < number ? "bg-zinc-100" : "bg-zinc-800",
              )}
            />
          ))}
        </ol>
        <div className="w-8" />
      </div>
      <h1 className="mt-8 text-3xl font-medium tracking-tight text-zinc-50 sm:text-4xl">
        {title}
      </h1>
      <p className="mt-3 text-zinc-400">{hint}</p>
      <div className="mt-10 w-full">{children}</div>
      {action && <div className="mt-10">{action}</div>}
    </m.section>
  );
}
