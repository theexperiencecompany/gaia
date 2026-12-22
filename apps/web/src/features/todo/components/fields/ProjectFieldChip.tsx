"use client";

import { Folder02Icon } from "@icons";
import type { Project } from "@/types/features/todoTypes";
import { inkFromColor } from "@/utils/colorUtils";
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
      <div style={{ color: inkFromColor(selectedProject.color || "#71717a") }}>
        <Folder02Icon width={18} height={18} />
      </div>
      <span className="truncate text-zinc-200">{selectedProject.name}</span>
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
              className="gap-2 rounded-md text-zinc-300"
            >
              <div style={{ color: inkFromColor(project.color || "#71717a") }}>
                <Folder02Icon width={18} height={18} />
              </div>
              <span className="truncate">{project.name}</span>
            </FieldChipOption>
          ))}

          {/* Hint */}
          <div className="mt-1 px-3 py-2">
            <p className="text-xs text-zinc-500">
              Type{" "}
              <span className="rounded bg-zinc-800 px-1 font-mono">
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
