"use client";

import { Chip, Switch } from "@heroui/react";
import { Delete02Icon, Link04Icon, PencilEdit02Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { Press } from "@/components/card-kit/press";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import type { Skill, SkillTarget } from "../api/types";
import { EXECUTOR_TARGET } from "../constants";
import { SkillTargetIcon } from "./SkillTargetIcon";

interface SkillRowProps {
  skill: Skill;
  /** Resolved metadata for the skill's target, if known. */
  targetMeta?: SkillTarget;
  /** Show the target chip inline (used in flat/search views, hidden in groups). */
  showTarget?: boolean;
  isDeleting?: boolean;
  onView: (skill: Skill) => void;
  onEdit: (skill: Skill) => void;
  onToggle: (skill: Skill, enabled: boolean) => void;
  onDelete: (skill: Skill) => void;
}

export function SkillRow({
  skill,
  targetMeta,
  showTarget = false,
  isDeleting = false,
  onView,
  onEdit,
  onToggle,
  onDelete,
}: Readonly<SkillRowProps>) {
  const isScoped = skill.target !== EXECUTOR_TARGET;

  return (
    <div className="group flex items-center gap-3 px-4 py-3 transition-colors hover:bg-tint">
      <Press
        onPress={() => onView(skill)}
        className="min-w-0 flex-1 cursor-pointer text-left"
      >
        <div className="flex items-center gap-2">
          <p className="truncate text-sm text-ink">{skill.name}</p>
          {showTarget && isScoped && targetMeta && (
            <Chip
              size="sm"
              variant="secondary"
              className="h-5 shrink-0 gap-1 pl-1.5"
            >
              <SkillTargetIcon
                value={targetMeta.value}
                icon={targetMeta.icon}
                size={12}
              />
              <Chip.Label
                className={toneVariants({
                  tone: "muted",
                  className: "px-1 text-xs",
                })}
              >
                {targetMeta.label}
              </Chip.Label>
            </Chip>
          )}
        </div>
        {skill.description && (
          <p className="mt-0.5 line-clamp-2 text-xs text-ink-muted">
            {skill.description}
          </p>
        )}
      </Press>

      {skill.source_url &&
        (skill.source === "github" || skill.source === "url") && (
          <a href={skill.source_url} target="_blank" rel="noopener noreferrer">
            <Chip
              size="sm"
              variant="secondary"
              className="h-6 shrink-0 cursor-pointer gap-1 pl-2"
            >
              {skill.source === "github" ? (
                getToolCategoryIcon("github", {
                  size: 14,
                  width: 14,
                  height: 14,
                  showBackground: false,
                })
              ) : (
                <Link04Icon className="size-3.5 text-ink-body" />
              )}
              <Chip.Label
                className={toneVariants({
                  tone: "muted",
                  className: "px-1 text-xs",
                })}
              >
                {skill.source === "github" ? "GitHub" : "Source"}
              </Chip.Label>
            </Chip>
          </a>
        )}

      <div className="flex shrink-0 items-center gap-1">
        <div className="flex items-center gap-1 opacity-0 transition-opacity group-hover:opacity-100">
          <GaiaButton
            isIconOnly
            size="sm"
            variant="ghost"
            aria-label={`Edit ${skill.name}`}
            onPress={() => onEdit(skill)}
          >
            <PencilEdit02Icon className="size-4 text-ink-muted" />
          </GaiaButton>
          <GaiaButton
            isIconOnly
            size="sm"
            variant="ghost"
            aria-label={`Delete ${skill.name}`}
            isPending={isDeleting}
            onPress={() => onDelete(skill)}
          >
            <Delete02Icon className="size-4" />
          </GaiaButton>
        </div>
        <Switch
          size="sm"
          isSelected={skill.enabled}
          onChange={(enabled) => onToggle(skill, enabled)}
          aria-label={`${skill.enabled ? "Disable" : "Enable"} ${skill.name}`}
        >
          <Switch.Content>
            <Switch.Control>
              <Switch.Thumb />
            </Switch.Control>
          </Switch.Content>
        </Switch>
      </div>
    </div>
  );
}
