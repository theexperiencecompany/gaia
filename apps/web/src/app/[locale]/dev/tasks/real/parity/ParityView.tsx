"use client";

import { useState } from "react";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import Segmented from "../../Segmented";
import TaskSection from "../../TaskSection";
import { REAL_TASKS_PATH } from "../realPaths";
import type {
  ParityFile,
  ParityRow,
  ParityStatus,
  SourceKind,
} from "../realTypes";
import UserSwitch, { type UserOption } from "../UserSwitch";
import ParityRowItem from "./ParityRowItem";
import {
  countByStatus,
  KIND_LABEL,
  STATUS_LABEL,
  STATUS_ORDER,
  sortRows,
} from "./parityModel";

type StatusFilter = ParityStatus | "all";
type KindFilter = SourceKind | "all";

/** Counts of a name, biggest first, as "count name" lines. */
function CountList({ counts }: { counts: Record<string, number> }) {
  const entries = Object.entries(counts).sort(([, a], [, b]) => b - a);
  return (
    <ul className="space-y-1">
      {entries.map(([name, count]) => (
        <li key={name} className="flex gap-3 text-[15px] leading-6">
          <span className="w-8 shrink-0 text-right tabular-nums text-zinc-500">
            {count}
          </span>
          <span className="min-w-0 text-zinc-200">{name}</span>
        </li>
      ))}
    </ul>
  );
}

/** What the founders still have to decide, and what removing projects and labels takes away. */
function Decisions({
  decisions,
  drop,
}: {
  decisions: ParityFile["decisions"];
  drop: ParityFile["drop_impact"];
}) {
  const [isListed, setIsListed] = useState(false);
  const labelCounts = Object.keys(drop.todos_per_label).length;
  return (
    <TaskSection
      id="decisions"
      title="To decide"
      description="Counts for both users together."
    >
      <div className="space-y-4 px-2 py-2">
        {Object.keys(decisions).length > 0 ? (
          <CountList counts={decisions} />
        ) : (
          <p className="text-[15px] leading-6 text-zinc-500">
            Nothing waits on a decision.
          </p>
        )}
        <p className="text-[15px] leading-6 text-zinc-300">
          {drop.todos_in_a_project} to-dos are in a project other than Inbox,
          and {drop.todos_with_user_labels} carry labels you made (
          {drop.user_label_count} labels). Dropping projects and labels removes
          them.
        </p>
        {(drop.todos_in_a_project > 0 || labelCounts > 0) && (
          <GaiaButton
            size="sm"
            variant="quiet"
            tone="faint"
            hoverTone="bright"
            inset="tight"
            aria-expanded={isListed}
            onPress={() => setIsListed((shown) => !shown)}
            className="-ml-2 h-7 min-w-0 text-[13px]"
          >
            {isListed ? "Hide which ones" : "Which projects and labels"}
          </GaiaButton>
        )}
        {isListed && (
          <div className="space-y-4">
            <CountList counts={drop.todos_per_project} />
            <CountList counts={drop.todos_per_label} />
          </div>
        )}
      </div>
    </TaskSection>
  );
}

/** One user's before and after for every to-do and workflow they had. */
export default function ParityView({
  users,
  current,
  rows,
  decisions,
  dropImpact,
}: {
  users: UserOption[];
  current: number;
  rows: ParityRow[];
  decisions: ParityFile["decisions"];
  dropImpact: ParityFile["drop_impact"];
}) {
  const [status, setStatus] = useState<StatusFilter>("all");
  const [kind, setKind] = useState<KindFilter>("all");
  const totals = countByStatus(rows);
  const shown = sortRows(rows).filter(
    (row) =>
      (status === "all" || row.status === status) &&
      (kind === "all" || row.source_kind === kind),
  );

  return (
    <div className="dark relative flex h-full w-full bg-primary-bg text-zinc-100 selection:bg-[#00364b] selection:text-accent">
      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[46rem] space-y-11 px-5 pb-32 pt-16">
          <div className="flex items-center justify-between px-2">
            <h1 className="text-[28px] font-semibold leading-tight tracking-[-0.02em] text-white">
              Before and after
            </h1>
            <LinkButton
              href={`${REAL_TASKS_PATH}?user=${current}`}
              size="sm"
              variant="quiet"
              tone="muted"
              hoverTone="bright"
            >
              Tasks
            </LinkButton>
          </div>

          <UserSwitch users={users} current={current} />

          <TaskSection
            id="totals"
            title="What changed"
            description={`${rows.length} to-dos and workflows, by their worst field.`}
          >
            <dl className="grid grid-cols-4 gap-3 px-2 py-3">
              {STATUS_ORDER.map((key) => (
                <div key={key}>
                  <dt className="text-[13px] text-zinc-500">
                    {STATUS_LABEL[key]}
                  </dt>
                  <dd className="text-[28px] font-semibold leading-tight tabular-nums text-zinc-50">
                    {totals[key]}
                  </dd>
                </div>
              ))}
            </dl>
          </TaskSection>

          <Decisions decisions={decisions} drop={dropImpact} />

          <TaskSection id="rows" title="Every item" count={shown.length}>
            <div className="flex flex-wrap gap-3 px-2 py-3">
              <Segmented<StatusFilter>
                label="Status"
                value={status}
                onChange={setStatus}
                options={[
                  { key: "all", label: "All" },
                  ...STATUS_ORDER.map((key) => ({
                    key,
                    label: STATUS_LABEL[key],
                  })),
                ]}
              />
              <Segmented<KindFilter>
                label="Kind"
                value={kind}
                onChange={setKind}
                options={[
                  { key: "all", label: "All" },
                  ...(Object.keys(KIND_LABEL) as SourceKind[]).map((key) => ({
                    key,
                    label: KIND_LABEL[key],
                  })),
                ]}
              />
            </div>
            <ul>
              {shown.map((row) => (
                <ParityRowItem
                  key={row.source_id}
                  row={row}
                  userIndex={current}
                />
              ))}
            </ul>
          </TaskSection>
        </div>
      </main>
    </div>
  );
}
