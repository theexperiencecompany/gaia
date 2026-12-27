"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { AppMark } from "@/features/tasks/components/asks/AppMark";
import { AskLine } from "@/features/tasks/components/asks/AskLine";
import { DraftMail } from "@/features/tasks/components/asks/DraftMail";
import { Tap } from "@/features/tasks/components/guide/Tap";
import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import { UndoPill } from "@/features/tasks/components/UndoBar";
import { useBeats } from "@/features/tasks/hooks/useBeats";
import { ASKED, REMINDER } from "@/features/tasks/model/guideTasks";

/** It opens, is pressed, and is on its way. */
const BEATS = [1000, 3400, 4300];
const nothing = () => undefined;

/** The one thing that needs you: what GAIA wrote, one press, and the way back. */
export function AsksYou() {
  const passed = useBeats(BEATS);
  const isSent = passed === BEATS.length;
  return (
    <div className="space-y-2">
      <SectionHeading
        id="guide-needs"
        category="follow_up"
        title={isSent ? "Nothing needs you" : "Needs you"}
        count={isSent ? undefined : 1}
      />
      <AnimatePresence mode="wait">
        {isSent ? (
          <m.div
            key="sent"
            initial={{ opacity: 0, y: 8 }}
            animate={{ opacity: 1, y: 0 }}
            className="flex justify-center pt-16"
          >
            <UndoPill message="Sending to Tom" />
          </m.div>
        ) : (
          <m.ul key="asked" exit={{ opacity: 0, y: -8 }}>
            <AskLine
              mark={<AppMark id="gmail" size={28} />}
              words={ASKED}
              isOpen={passed > 0}
              onToggle={nothing}
            >
              <div
                className={surfaceVariants({
                  tone: "panel",
                  className: "@container space-y-4 text-sm leading-6",
                })}
              >
                <DraftMail draft={REMINDER} facts={[]} />
                <div className="flex gap-2">
                  <span className="relative">
                    <GaiaButton size="sm" variant="primary" className="text-sm">
                      Send to Tom
                    </GaiaButton>
                    {passed > 1 && <Tap />}
                  </span>
                  <GaiaButton
                    size="sm"
                    variant="default-soft"
                    className="text-sm"
                  >
                    Later
                  </GaiaButton>
                </div>
              </div>
            </AskLine>
          </m.ul>
        )}
      </AnimatePresence>
    </div>
  );
}
