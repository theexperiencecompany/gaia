"use client";

import { Popover, Separator, Switch } from "@heroui/react";
import { FilterIcon } from "@icons";
import type { ReactNode } from "react";

import {
  separatorVariants,
  switchVariants,
} from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import PickMenu from "@/features/tasks/components/PickMenu";
import { SearchField } from "@/features/tasks/components/SearchField";
import Segmented from "@/features/tasks/components/Segmented";
import type { TaskAppRef } from "@/features/tasks/model/taskModel.types";
import {
  DEFAULT_VIEW,
  isDefaultView,
  type SortKey,
  type TaskView,
} from "@/features/tasks/model/viewModel";

const SORTS: { id: SortKey; label: string }[] = [
  { id: "due", label: "Due date" },
  { id: "priority", label: "Priority" },
  { id: "newest", label: "Newest" },
  { id: "name", label: "Name" },
];

const OWNERS: { key: TaskView["owner"]; label: string }[] = [
  { key: "all", label: "All" },
  { key: "you", label: "Me" },
  { key: "gaia", label: "GAIA" },
];

const smallSwitch = switchVariants({ size: "sm" });

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex h-10 items-center justify-between gap-4 text-sm text-ink-muted">
      {label}
      {children}
    </div>
  );
}

function ToggleRow({
  label,
  isOn,
  onChange,
}: {
  label: string;
  isOn: boolean;
  onChange: (isOn: boolean) => void;
}) {
  return (
    <Row label={label}>
      <Switch aria-label={label} isSelected={isOn} onChange={onChange}>
        <Switch.Content>
          <Switch.Control className={smallSwitch.control()}>
            <Switch.Thumb className={smallSwitch.thumb()} />
          </Switch.Control>
        </Switch.Content>
      </Switch>
    </Row>
  );
}

/** How the page is sorted and filtered, behind one round button that lights up when it isn't the default. */
export default function ViewMenu({
  view,
  apps,
  onChange,
  onHow,
}: {
  view: TaskView;
  /** The apps the tasks on the page use. */
  apps: TaskAppRef[];
  onChange: (view: TaskView) => void;
  /** Plays how the page works. */
  onHow: () => void;
}) {
  const isDefault = isDefaultView(view);
  const set = (patch: Partial<TaskView>) => onChange({ ...view, ...patch });
  return (
    <Popover>
      <GaiaButton
        isIconOnly
        size="sm"
        variant={isDefault ? "default-soft" : "default-soft"}
        tone={isDefault ? "muted" : "default"}
        hoverTone={isDefault ? "ink" : "none"}
        aria-label={
          isDefault ? "Search and filter" : "Search and filter, active"
        }
        className="size-8 min-w-8"
      >
        <FilterIcon className="size-4" />
      </GaiaButton>
      <Popover.Content
        placement="bottom end"
        offset={8}
        className={shapeVariants({ shape: "xl", className: "w-[19rem]" })}
      >
        <div className="px-4 pt-4 pb-2">
          <SearchField
            value={view.query}
            onChange={(query) => set({ query })}
            placeholder="Search tasks"
            className="mb-1.5 w-full"
          />
          <Row label="Sort by">
            <PickMenu
              label="Sort by"
              summary={SORTS.find((sort) => sort.id === view.sort)?.label ?? ""}
              options={SORTS}
              selected={[view.sort]}
              isMultiple={false}
              onPick={(id) => {
                const picked = SORTS.find((sort) => sort.id === id);
                if (picked) set({ sort: picked.id });
              }}
            />
          </Row>
          <Row label="Who">
            <div className="w-52">
              <Segmented
                label="Who"
                options={OWNERS}
                value={view.owner}
                onChange={(owner) => set({ owner })}
              />
            </div>
          </Row>
          {apps.length > 0 && (
            <Row label="App">
              <PickMenu
                label="App"
                summary={
                  apps.find((app) => app.id === view.app)?.name ?? "Any app"
                }
                isPlaceholder={view.app === "all"}
                options={[
                  { id: "all", label: "Any app" },
                  ...apps.map(({ id, name }) => ({ id, label: name })),
                ]}
                selected={[view.app]}
                isMultiple={false}
                onPick={(app) => set({ app })}
              />
            </Row>
          )}
          <Separator
            className={separatorVariants({
              surface: "raised",
              className: "my-1.5",
            })}
          />
          <ToggleRow
            label="Show completed"
            isOn={view.showDone}
            onChange={(showDone) => set({ showDone })}
          />
          <ToggleRow
            label="Show paused"
            isOn={view.showOff}
            onChange={(showOff) => set({ showOff })}
          />
          <div className="flex items-center justify-between">
            <GaiaButton
              size="sm"
              variant="text"
              inset="none"
              tone="faint"
              hoverTone="ink"
              onPress={onHow}
              className="h-8 min-w-0 text-sm"
            >
              How Tasks works
            </GaiaButton>
            {!isDefault && (
              <GaiaButton
                size="sm"
                variant="text"
                inset="none"
                tone="faint"
                hoverTone="ink"
                onPress={() => onChange(DEFAULT_VIEW)}
                className="h-8 min-w-0 text-sm"
              >
                Reset
              </GaiaButton>
            )}
          </div>
        </div>
      </Popover.Content>
    </Popover>
  );
}
