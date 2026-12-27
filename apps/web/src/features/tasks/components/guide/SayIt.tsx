"use client";

import * as m from "motion/react-m";
import { useMemo } from "react";

import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import { SentenceField } from "@/features/tasks/components/SentenceField";
import { TaskRows } from "@/features/tasks/components/TaskRows";
import { useBeats } from "@/features/tasks/hooks/useBeats";
import { NUMBERS, SAID } from "@/features/tasks/model/guideTasks";
import { readSentence } from "@/features/tasks/model/sentenceModel";

const LETTER_MS = 45;
const STARTS_MS = 500;
/** One moment a letter, then the one it becomes a task at. */
const BEATS = [
  ...Array.from(SAID, (_, at) => STARTS_MS + at * LETTER_MS),
  STARTS_MS + SAID.length * LETTER_MS + 900,
];
const nothing = () => undefined;

/** You say it once, and it is on GAIA's list with the day it read in your words. */
export function SayIt() {
  const passed = useBeats(BEATS);
  const typed = SAID.slice(0, passed);
  const { marks } = useMemo(() => readSentence(typed), [typed]);
  const isTask = passed === BEATS.length;
  return (
    <div className="space-y-8">
      <div className="h-14">
        <SentenceField
          value={typed}
          marks={marks}
          onChange={nothing}
          onSubmit={nothing}
        />
      </div>
      {isTask && (
        <m.div
          initial={{ opacity: 0, y: 16 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, ease: "easeOut" }}
          className="space-y-2"
        >
          <SectionHeading
            id="guide-gaia"
            category="gaia"
            title="What GAIA is doing"
            count={1}
          />
          <TaskRows tasks={[NUMBERS]} onOpen={nothing} onToggleDone={nothing} />
        </m.div>
      )}
    </div>
  );
}
