"use client";

import { Modal } from "@heroui/react";
import { domMax, LazyMotion } from "motion/react";
import { useState } from "react";

import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { PlaceDots } from "@/features/tasks/components/asks/PlaceDots";
import { scenesFor } from "@/features/tasks/components/guide/scenes";
import { track } from "@/lib/analytics";

/** How Tasks works: one small job from start to end, a sentence and a picture at a time, at your own pace. */
export function TasksGuide({
  hadThemBefore,
  onClose,
}: {
  /** They used Todos or Workflows, so they hear where those went. */
  hadThemBefore: boolean;
  onClose: () => void;
}) {
  const [scenes] = useState(() => scenesFor(hadThemBefore));
  const [at, setAt] = useState(0);
  const { title, line, Shown } = scenes[at];
  const isLast = at === scenes.length - 1;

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
          <Modal.Dialog
            aria-label="How Tasks works"
            className={modalVariants({ size: "xl" })}
          >
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Body className="space-y-6">
              <div aria-live="polite" className="space-y-1 pr-8">
                <h3 className="text-2xl leading-8 font-medium text-ink-strong">
                  {title}
                </h3>
                <p className="text-lg leading-7 text-pretty text-ink-muted">
                  {line}
                </p>
              </div>
              {/* To be looked at: nothing in it is there to press. */}
              <div
                inert
                aria-hidden
                className="flex h-72 items-center justify-center rounded-3xl bg-page p-6"
              >
                <LazyMotion features={domMax}>
                  <Shown key={at} />
                </LazyMotion>
              </div>
            </Modal.Body>
            <Modal.Footer className="flex items-center gap-2">
              <span className="mr-auto">
                <PlaceDots at={at + 1} of={scenes.length} />
              </span>
              {at > 0 && (
                <GaiaButton
                  variant="default-soft"
                  onPress={() => setAt(at - 1)}
                >
                  Back
                </GaiaButton>
              )}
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
