"use client";

import { Settings01Icon } from "@icons";
import { type ReactNode, useEffect, useRef } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronLeft, ChevronRight } from "@/components/shared/icons";
import { AskNotices } from "@/features/tasks/components/asks/AskNotices";
import { PlaceDots } from "@/features/tasks/components/asks/PlaceDots";
import { StepButton } from "@/features/tasks/components/asks/StepButton";
import { UndoBar } from "@/features/tasks/components/UndoBar";
import type { AskNotice } from "@/features/tasks/model/askModel.types";

/** Where this task stands among those listed with it. */
export interface AskPlace {
  at: number;
  of: number;
  onBack?: () => void;
  onNext?: () => void;
}

/** The page every task is read on: where you are, its title, the rest, and what you can do at its foot. */
export function AskFrame({
  place,
  heading,
  notices = [],
  counts,
  settings,
  onClose,
  onDetails,
  dock,
  children,
}: {
  place: AskPlace;
  heading: ReactNode;
  notices?: AskNotice[];
  /** What there is of it so far, as chips. */
  counts?: ReactNode;
  /** How the task is set, straight under its title. */
  settings?: ReactNode;
  onClose: () => void;
  /** Shows or hides the task's own settings; unset where they show already, or belong to several tasks. */
  onDetails?: () => void;
  dock: ReactNode;
  children: ReactNode;
}) {
  // The keys that scroll a page work at once, and a screen reader starts at the top.
  const page = useRef<HTMLDivElement>(null);
  useEffect(() => page.current?.focus({ preventScroll: true }), []);
  return (
    <main className="@container flex h-full w-full flex-col text-ink">
      <div className="grid h-13 shrink-0 grid-cols-[1fr_auto_1fr] items-center gap-2 px-4">
        <GaiaButton
          size="sm"
          variant="quiet"
          tone="body"
          hoverTone="ink"
          onPress={onClose}
          className="justify-self-start text-sm"
        >
          <ChevronLeft className="size-4" />
          Tasks
        </GaiaButton>
        {place.of > 1 ? <PlaceDots at={place.at} of={place.of} /> : <span />}
        <div className="flex items-center gap-1 justify-self-end">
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
              <Settings01Icon className="size-4" />
            </GaiaButton>
          )}
        </div>
      </div>

      <div
        ref={page}
        tabIndex={-1}
        className="min-h-0 flex-1 overflow-y-auto mask-b-from-95% outline-none"
      >
        <article className="mx-auto w-full max-w-3xl space-y-8 px-5 pt-6 pb-16 text-base leading-6">
          <header>
            <h1
              dir="auto"
              className="text-2xl leading-8 font-medium text-pretty text-ink-strong wrap-anywhere"
            >
              {heading}
            </h1>
            {notices.length > 0 && (
              <div className="space-y-1.5 pt-3">
                <AskNotices notices={notices} />
              </div>
            )}
            {counts && <div className="flex gap-1.5 pt-3">{counts}</div>}
            {settings}
          </header>
          {children}
        </article>
      </div>

      <div className="relative shrink-0 px-4 pb-6">
        <div className="absolute inset-x-0 bottom-full mb-3">
          <UndoBar />
        </div>
        {dock}
      </div>
    </main>
  );
}
