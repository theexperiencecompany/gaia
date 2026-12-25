"use client";

import { Calendar03Icon, MoreHorizontalIcon } from "@icons";
import type { ReactNode } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronLeft, ChevronRight } from "@/components/shared/icons";
import { StepButton } from "@/features/tasks/components/asks/StepButton";
import type { DueWords } from "@/features/tasks/model/askModel.types";
import { cn } from "@/lib/utils";

/** Where this ask stands among all that wait for you. */
export interface AskPlace {
  at: number;
  of: number;
  onBack?: () => void;
  onNext?: () => void;
}

/** The page every ask is read on: where you are, the question as its title, the rest, and the answers at its foot. */
export function AskFrame({
  place,
  happened,
  question,
  due,
  onClose,
  onDetails,
  dock,
  children,
}: {
  place: AskPlace;
  happened?: ReactNode;
  question: string;
  due?: DueWords;
  onClose: () => void;
  /** Opens the task's own settings. */
  onDetails?: () => void;
  dock: ReactNode;
  children: ReactNode;
}) {
  return (
    <main className="@container flex h-full w-full flex-col text-ink">
      <div className="flex h-13 shrink-0 items-center justify-between px-4">
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="body"
          hoverTone="ink"
          onPress={onClose}
        >
          <ChevronLeft className="size-4" />
          Tasks
        </GaiaButton>
        <div className="flex items-center gap-1">
          <span className="px-2 text-sm tabular-nums text-ink-faint">
            {place.at} of {place.of}
          </span>
          {/* A phone has no room for these beside the answers. */}
          <StepButton
            label="Previous"
            size="sm"
            onStep={place.onBack}
            className="@md:hidden"
          >
            <ChevronLeft className="size-4" />
          </StepButton>
          <StepButton
            label="Next"
            size="sm"
            onStep={place.onNext}
            className="@md:hidden"
          >
            <ChevronRight className="size-4" />
          </StepButton>
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto">
        <article className="mx-auto w-full max-w-3xl space-y-8 px-5 pt-6 pb-10">
          <header className="flex items-start justify-between gap-4">
            <div className="space-y-3">
              <h1
                dir="auto"
                className="text-2xl leading-8 font-medium text-ink-strong wrap-anywhere"
              >
                {happened && (
                  <span className="block text-ink-muted">{happened}</span>
                )}
                {question}
              </h1>
              {due && (
                <p
                  className={cn(
                    "flex items-center gap-2 text-sm",
                    due.isPressing ? "text-warning" : "text-ink-muted",
                  )}
                >
                  <Calendar03Icon className="size-4" />
                  {due.text}
                </p>
              )}
            </div>
            {onDetails && (
              <GaiaButton
                isIconOnly
                size="sm"
                variant="quiet"
                tone="muted"
                hoverTone="ink"
                aria-label="Task settings"
                onPress={onDetails}
              >
                <MoreHorizontalIcon className="size-4" />
              </GaiaButton>
            )}
          </header>
          <div className="space-y-4">{children}</div>
        </article>
      </div>

      <div className="shrink-0 px-4 pt-2 pb-6">{dock}</div>
    </main>
  );
}
