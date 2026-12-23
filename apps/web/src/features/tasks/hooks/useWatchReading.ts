"use client";

import { useCallback, useRef, useState } from "react";

import { tasksApi } from "@/features/tasks/api/tasksApi";
import type { TaskWhen } from "@/features/tasks/model/taskModel.types";
import { onWatch } from "@/features/tasks/model/watchModel";

type Phase =
  | { kind: "writing" }
  | { kind: "checking" }
  | { kind: "set" }
  | { kind: "question"; question: string }
  | { kind: "failed"; line: string };

const FAILED = "GAIA couldn't check that. Try it again.";

/**
 * GAIA reading "tell me when ...": it works out what to watch and looks once for real.
 * Only a watch it can see comes back; a missing detail is one question, anything else is said.
 */
export function useWatchReading(first: "writing" | "set" = "writing") {
  const [phase, setPhase] = useState<Phase>({ kind: first });
  // Only the last sentence's answer counts, however long an earlier one takes.
  const asked = useRef(0);

  const read = useCallback(
    async (sentence: string): Promise<TaskWhen | undefined> => {
      asked.current += 1;
      const turn = asked.current;
      setPhase({ kind: "checking" });
      const said = await tasksApi.readWatch(sentence).catch(() => undefined);
      if (turn !== asked.current) return undefined;
      if (said?.question) {
        setPhase({ kind: "question", question: said.question });
        return undefined;
      }
      if (!said?.watch) {
        setPhase({ kind: "failed", line: said?.trouble ?? FAILED });
        return undefined;
      }
      setPhase({ kind: "set" });
      const { watch } = said;
      return onWatch(
        {
          sentence: watch.sentence,
          kind: watch.template,
          source: watch.source,
          condition: watch.condition,
          reading: said.reading
            ? { value: said.reading, at: new Date().toISOString() }
            : undefined,
          everyMinutes: watch.every_minutes,
          confirmTwice: false,
          expiresAt: watch.expires_at ?? undefined,
          alerts: 0,
        },
        watch.max_fires ? { afterRuns: watch.max_fires } : undefined,
      );
    },
    [],
  );

  const settle = useCallback(() => setPhase({ kind: "set" }), []);
  const restart = useCallback(() => {
    asked.current += 1;
    setPhase({ kind: "writing" });
  }, []);

  return { phase, read, settle, restart };
}
