"use client";

import { PlusSignIcon, PuzzleIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useMemo } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IconTile } from "@/components/shared/IconTile";
import type { Skill, SkillTarget } from "../api/types";
import { EXECUTOR_TARGET } from "../constants";
import { skillMatchesQuery } from "../utils";
import { SkillGroup } from "./SkillGroup";
import { SkillListSkeleton } from "./SkillListSkeleton";
import { SkillRow } from "./SkillRow";
import { SkillTargetIcon } from "./SkillTargetIcon";

interface SkillsListProps {
  skills: Skill[];
  /** value → target lookup, built once by the parent. */
  targetByValue: Map<string, SkillTarget>;
  loading: boolean;
  query: string;
  deletingId: string | null;
  onCreate: () => void;
  onView: (skill: Skill) => void;
  onEdit: (skill: Skill) => void;
  onToggle: (skill: Skill, enabled: boolean) => void;
  onDelete: (skill: Skill) => void;
}

export function SkillsList({
  skills,
  targetByValue,
  loading,
  query,
  deletingId,
  onCreate,
  onView,
  onEdit,
  onToggle,
  onDelete,
}: Readonly<SkillsListProps>) {
  const isSearching = query.trim().length > 0;
  const visible = isSearching
    ? skills.filter((s) => skillMatchesQuery(s.name, s.description, query))
    : skills;

  const active = visible.filter((s) => targetByValue.has(s.target));
  const inactive = visible.filter((s) => !targetByValue.has(s.target));

  const activeTargets = useMemo(() => {
    const present = [...new Set(active.map((s) => s.target))];
    return present.sort((a, b) => {
      if (a === EXECUTOR_TARGET) return -1;
      if (b === EXECUTOR_TARGET) return 1;
      const la = targetByValue.get(a)?.label ?? a;
      const lb = targetByValue.get(b)?.label ?? b;
      return la.localeCompare(lb);
    });
  }, [active, targetByValue]);

  // Folders only when scoping varies; a pure executor list stays flat.
  const grouped =
    !isSearching &&
    (activeTargets.length > 1 || activeTargets[0] !== EXECUTOR_TARGET);

  const row = (skill: Skill, showTarget: boolean) => (
    <SkillRow
      key={skill.id}
      skill={skill}
      targetMeta={targetByValue.get(skill.target)}
      showTarget={showTarget}
      isDeleting={deletingId === skill.id}
      onView={onView}
      onEdit={onEdit}
      onToggle={onToggle}
      onDelete={onDelete}
    />
  );

  if (loading) {
    return <SkillListSkeleton />;
  }

  if (visible.length === 0) {
    return <EmptyState searching={isSearching} onCreate={onCreate} />;
  }

  return (
    <div className="space-y-3">
      {grouped ? (
        activeTargets.map((targetValue) => {
          const meta = targetByValue.get(targetValue);
          const rows = active.filter((s) => s.target === targetValue);
          return (
            <SkillGroup
              key={targetValue}
              icon={
                meta ? (
                  <SkillTargetIcon
                    value={meta.value}
                    icon={meta.icon}
                    size={20}
                  />
                ) : (
                  <PuzzleIcon className="size-5 text-ink-muted" />
                )
              }
              label={meta?.label ?? targetValue}
              count={rows.length}
            >
              {rows.map((s) => row(s, false))}
            </SkillGroup>
          );
        })
      ) : (
        <div className="divide-y divide-line overflow-hidden rounded-2xl bg-panel">
          {active.map((s) => row(s, isSearching))}
        </div>
      )}

      {inactive.length > 0 && (
        <SkillGroup
          icon={<PuzzleIcon className="size-5 text-ink-faint" />}
          label="Inactive"
          count={inactive.length}
          deactivated
          defaultOpen={false}
        >
          {inactive.map((s) => row(s, true))}
        </SkillGroup>
      )}
    </div>
  );
}

function EmptyState({
  searching,
  onCreate,
}: Readonly<{
  searching: boolean;
  onCreate: () => void;
}>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        pad: "none",
        className:
          "flex flex-col items-center justify-center px-6 py-14 text-center",
      })}
    >
      <IconTile size="md" className="mb-3">
        <PuzzleIcon className="size-6 text-ink-faint" />
      </IconTile>
      <p className="text-sm text-ink-body">
        {searching ? "No skills match your search" : "No skills yet"}
      </p>
      {!searching && (
        <>
          <p className="mt-1 max-w-sm text-xs text-ink-faint">
            Skills are reusable workflows your assistant can follow, like
            triaging your inbox or planning your day.
          </p>
          <GaiaButton
            size="sm"
            shape="md"
            className="mt-4"
            onPress={onCreate}
            variant="primary"
          >
            <PlusSignIcon className="size-4" />
            New skill
          </GaiaButton>
        </>
      )}
    </div>
  );
}
