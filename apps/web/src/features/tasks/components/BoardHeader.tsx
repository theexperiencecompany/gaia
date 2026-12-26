"use client";

import { PlusSignIcon } from "@icons";

import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { SectionHeading } from "@/features/tasks/components/SectionHeading";
import ViewMenu from "@/features/tasks/components/ViewMenu";
import { EXPLORE_PATH } from "@/features/tasks/constants";
import type { TaskAppRef } from "@/features/tasks/model/taskModel.types";
import type { TaskView } from "@/features/tasks/model/viewModel";

/** The top line of the Tasks page: how much needs you, and what you can do from anywhere on it. */
export function BoardHeader({
  waiting,
  isSettled,
  view,
  apps,
  onView,
  onNew,
  onStart,
}: {
  /** How many things need you. */
  waiting: number;
  /** All tasks are here, so none waiting is good news and not one still to load. */
  isSettled: boolean;
  view: TaskView;
  apps: TaskAppRef[];
  onView: (view: TaskView) => void;
  onNew: () => void;
  /** Opens the first of them on a page of its own. */
  onStart: () => void;
}) {
  return (
    // By its own width, not the window's: an open task's panel leaves it half of a wide one.
    <div className="@container">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-2">
        {(waiting > 0 || isSettled) && (
          <SectionHeading
            id="needs-you"
            title={waiting > 0 ? "Needs you" : "Nothing needs you"}
            count={waiting || undefined}
          />
        )}
        <div className="ml-auto flex items-center gap-1">
          <span className="@max-md:hidden">
            <ViewMenu view={view} apps={apps} onChange={onView} />
          </span>
          <LinkButton
            href={EXPLORE_PATH}
            size="sm"
            variant="quiet"
            tone="muted"
            hoverTone="ink"
            className="text-sm @max-md:hidden"
          >
            Explore
          </LinkButton>
          <GaiaButton
            size="sm"
            variant="default-soft"
            tone="ink"
            onPress={onNew}
            data-keyboard-shortcut="create-task"
            className="text-sm"
          >
            <PlusSignIcon className="size-4" />
            <span className="@max-xl:sr-only">New task</span>
          </GaiaButton>
          {waiting > 1 && (
            <GaiaButton
              size="sm"
              variant="primary"
              onPress={onStart}
              className="ml-1 text-sm"
            >
              Go one by one
            </GaiaButton>
          )}
        </div>
      </div>
    </div>
  );
}
