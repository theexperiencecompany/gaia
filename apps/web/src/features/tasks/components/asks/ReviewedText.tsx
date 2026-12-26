import type { AskFact } from "@shared/api/generated";
import { useMemo } from "react";

import { CheckedText } from "@/features/tasks/components/asks/CheckedText";
import {
  cutAtOwn,
  type IsShared,
  sharedRuns,
} from "@/features/tasks/model/ownParts";

/** Past this much of it new, marking what changed marks everything. */
const MARKED_UP_TO = 0.6;

/**
 * A text to read before it goes out. What was changed in it is marked; in one of several alike,
 * what only this one says is in bold.
 */
export function ReviewedText({
  text,
  before,
  facts,
  isShared,
}: {
  text: string;
  /** How it read before it was changed; unset while it was not. */
  before?: string;
  facts: AskFact[];
  isShared?: IsShared;
}) {
  const runs = useMemo(() => {
    const known = before === undefined ? isShared : sharedRuns([before]);
    return known && cutAtOwn(text, known);
  }, [text, before, isShared]);
  const own = runs
    ?.filter((run) => run.isOwn)
    .map((run) => run.text)
    .join("");
  const isAllNew = (own?.length ?? 0) > text.length * MARKED_UP_TO;
  if (!runs || isAllNew) return <CheckedText text={text} facts={facts} />;
  if (before === undefined)
    return runs.map((run) => (
      <span
        key={run.at}
        className={
          run.isOwn ? "font-semibold text-ink-strong" : "text-ink-body"
        }
      >
        {run.text}
      </span>
    ));
  return runs.map((run) => {
    if (!run.isOwn) return <span key={run.at}>{run.text}</span>;
    const words = run.text.trimEnd();
    return (
      <span key={run.at}>
        <mark className="rounded-sm bg-accent-soft text-ink-strong">
          {words}
        </mark>
        {run.text.slice(words.length)}
      </span>
    );
  });
}
