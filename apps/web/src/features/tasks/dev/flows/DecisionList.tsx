"use client";

import { useReactFlow } from "@xyflow/react";

import { Press } from "@/components/card-kit/press";
import { MetaChip } from "@/features/tasks/components/MetaChip";
import { useFlowNotes } from "@/features/tasks/dev/flows/flowNotes";
import { VERDICTS } from "@/features/tasks/dev/flows/stateNodes";
import {
  DECISIONS,
  decisionOf,
  idOf,
  KINDS,
  ROUNDS,
} from "@/features/tasks/dev/flows/states";

const TITLES = new Map(KINDS.map(({ id, title }) => [id, title]));

/** Everything to decide, in short; pressing one flies the board to it. */
function DecisionRow({ decision }: { decision: (typeof DECISIONS)[number] }) {
  const { fitView } = useReactFlow();
  const id = idOf(decision);
  const chosen = useFlowNotes(({ notes }) => notes[decisionOf(id)]);
  const { label, tone } = VERDICTS[decision.verdict];
  return (
    <Press
      onPress={() =>
        void fitView({ nodes: [{ id }], duration: 500, maxZoom: 0.9 })
      }
      className="flex w-full items-start gap-3 rounded-xl px-2 py-2 text-left hover:bg-tint"
    >
      <span className="w-5 shrink-0 text-right text-sm leading-5 tabular-nums text-ink-muted">
        {decision.number}
      </span>
      <span className="min-w-0 flex-1 space-y-1">
        <span className="flex items-center gap-2 text-sm leading-5 text-ink-muted">
          {TITLES.get(decision.kind)}
          <MetaChip tone={tone}>{label}</MetaChip>
          {chosen && <span className="ml-auto text-accent">{chosen}</span>}
        </span>
        <span className="block text-sm leading-5">{decision.problem}</span>
      </span>
    </Press>
  );
}

/** Everything to decide, in the order I would do it; pressing one flies the board to it. */
export function DecisionList() {
  const left = useFlowNotes(
    ({ notes }) =>
      DECISIONS.filter((decision) => !notes[decisionOf(idOf(decision))]).length,
  );
  return (
    <aside className="flex h-full w-96 shrink-0 flex-col gap-5 overflow-y-auto border-r border-line bg-page p-3 text-ink">
      <h1 className="px-2 pt-2 text-lg font-medium">
        {left > 0 ? `${left} things to decide` : "All decided"}
      </h1>
      {ROUNDS.map(({ id, title }) => (
        <section key={id}>
          <h2 className="px-2 pb-1 text-sm font-medium text-ink-muted">
            {title}
          </h2>
          {DECISIONS.filter(({ round }) => round === id).map((decision) => (
            <DecisionRow key={decision.number} decision={decision} />
          ))}
        </section>
      ))}
    </aside>
  );
}
