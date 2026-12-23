"use client";

import { Folder02Icon } from "@icons";
import type { Project } from "@/types/features/todoTypes";

import BaseFieldChip from "./BaseFieldChip";
import FieldChipOption from "./FieldChipOption";

interface ProjectFieldChipProps {
  value?: string;
  projects: Project[];
  onChange: (projectId: string) => void;
  className?: string;
}

export default function ProjectFieldChip({
  value,
  projects,
  onChange,
  className,
}: ProjectFieldChipProps) {
  const selectedProject = projects.find((project) => project.id === value);
  const displayValue = selectedProject?.name;

  // Create a custom display value with project color indicator
  const displayValueWithColor = selectedProject ? (
    <div className="flex items-center gap-2">
      <div
        className="text-picked"
        style={{
          "--picked": selectedProject.color || "var(--color-ink-faint)",
        }}
      >
        <Folder02Icon width={18} height={18} />
      </div>
      <span className="truncate text-ink">{selectedProject.name}</span>
    </div>
  ) : undefined;

  return (
    <BaseFieldChip
      label="Project"
      value={displayValueWithColor || displayValue}
      placeholder="Project"
      icon={selectedProject ? undefined : <Folder02Icon size={14} />}
      variant={selectedProject ? "primary" : "default"}
      className={className}
    >
      {({ onClose }) => (
        <div className="p-1">
          {projects.map((project) => (
            <FieldChipOption
              key={project.id}
              onSelect={() => {
                onChange(project.id);
                onClose();
              }}
              className="gap-2 rounded-md text-ink-body"
            >
              <div
                className="text-picked"
                style={{
                  "--picked": project.color || "var(--color-ink-faint)",
                }}
              >
                <Folder02Icon width={18} height={18} />
              </div>
              <span className="truncate">{project.name}</span>
            </FieldChipOption>
          ))}

          {/* Hint */}
          <div className="mt-1 px-3 py-2">
            <p className="text-xs text-ink-faint">
              Type{" "}
              <span className="rounded bg-card px-1 font-mono">
                @{projects[0]?.name || "project"}
              </span>{" "}
              in title/description to select
            </p>
          </div>
        </div>
      )}
    </BaseFieldChip>
  );
}
