"use client";

import { Modal } from "@heroui/react";
import { domMax, LazyMotion, useReducedMotion } from "motion/react";
import { useEffect, useState } from "react";

import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { scenesFor } from "@/features/tasks/components/guide/scenes";
import { track } from "@/lib/analytics";
import { cn } from "@/lib/utils";

/** Which scene plays, one bar each; a press goes to that one. */
function Bars({
  count,
  at,
  onGo,
}: {
  count: number;
  at: number;
  onGo: (to: number) => void;
}) {
  return (
    <div className="flex flex-1 items-center gap-1.5">
      {Array.from({ length: count }, (_, bar) => (
        <GaiaButton
          key={`bar-${String(bar)}`}
          variant="text"
          inset="none"
          aria-label={`Part ${bar + 1} of ${count}`}
          aria-current={bar === at ? "step" : undefined}
          onPress={() => onGo(bar)}
          className="h-8 w-8 min-w-0"
        >
          <span
            className={cn(
              "block h-1 w-full rounded-full transition-colors",
              bar <= at ? "bg-accent" : "bg-control",
            )}
          />
        </GaiaButton>
      ))}
    </div>
  );
}

/** How Tasks works, as a short film played with its own parts. */
export function TasksGuide({
  hadThemBefore,
  onClose,
}: {
  /** They used Todos or Workflows, so where those went comes first. */
  hadThemBefore: boolean;
  onClose: () => void;
}) {
  const [scenes] = useState(() => scenesFor(hadThemBefore));
  const [at, setAt] = useState(0);
  const isStill = useReducedMotion() ?? false;
  const { title, line, Shown, lastsMs } = scenes[at];
  const isLast = at === scenes.length - 1;

  useEffect(() => {
    if (isStill || isLast) return;
    const next = setTimeout(() => setAt(at + 1), lastsMs);
    return () => clearTimeout(next);
  }, [at, isLast, isStill, lastsMs]);

  const close = () => {
    track("task:guide_closed", {
      parts_seen: at + 1,
      parts: scenes.length,
      had_them_before: hadThemBefore,
    });
    onClose();
  };

  return (
    <Modal isOpen onOpenChange={close}>
      <Modal.Backdrop variant="blur">
        <Modal.Container>
          <Modal.Dialog className={modalVariants({ size: "2xl" })}>
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header>How Tasks works</Modal.Header>
            <Modal.Body className="space-y-6">
              {/* To be looked at: nothing in it is there to press. */}
              <div
                inert
                aria-hidden
                className="@container h-90 overflow-hidden rounded-3xl bg-page p-6"
              >
                <LazyMotion features={domMax}>
                  <Shown key={at} />
                </LazyMotion>
              </div>
              <div aria-live="polite" className="min-h-20 space-y-1.5">
                <h3 className="text-xl leading-7 font-medium text-ink-strong">
                  {title}
                </h3>
                <p className="text-base leading-6 text-pretty text-ink-muted">
                  {line}
                </p>
              </div>
            </Modal.Body>
            <Modal.Footer className="flex items-center gap-4">
              <Bars count={scenes.length} at={at} onGo={setAt} />
              <GaiaButton
                variant="primary"
                onPress={isLast ? close : () => setAt(at + 1)}
              >
                {isLast ? "Got it" : "Next"}
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}
