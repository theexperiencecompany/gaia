import { InputGroup, Popover, Tooltip } from "@heroui/react";
import { Search01Icon } from "@icons";
import { toneVariants } from "@shared/cards/tone";
import { type ReactNode, useMemo, useState } from "react";
import {
  inputVariants,
  overlayVariants,
} from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import {
  SUGGESTED_TASK_ICONS,
  searchTaskIcons,
  TASK_ICON_CATALOG,
  TASK_ICON_MAP,
  type TaskIconDef,
  taskIconLabel,
} from "@/features/tasks/icons/taskIconCatalog";
import {
  DEFAULT_TASK_ICON_COLOR,
  TASK_ICON_COLORS,
} from "@/features/tasks/icons/taskIconStyle";
import type { Task } from "@/features/tasks/model/taskModel.types";
import { cn } from "@/lib/utils";

interface TaskIconPickerProps {
  icon: Task["icon"];
  onChange: (icon: Task["icon"]) => void;
  /** What the tile shows until an icon is chosen. */
  emptyIcon: ReactNode;
}

interface IconGridProps {
  icons: TaskIconDef[];
  selectedName: string | null | undefined;
  onPick: (def: TaskIconDef) => void;
}

function IconGrid({ icons, selectedName, onPick }: Readonly<IconGridProps>) {
  return (
    <div className="grid grid-cols-8 gap-1">
      {icons.map((def) => (
        <Tooltip key={def.name} delay={300} closeDelay={0}>
          <GaiaButton
            isIconOnly
            size="sm"
            variant={selectedName === def.name ? "default-solid" : "ghost"}
            tone="body"
            aria-label={taskIconLabel(def.name)}
            onPress={() => onPick(def)}
          >
            <def.Icon size={18} />
          </GaiaButton>
          <Tooltip.Content>{taskIconLabel(def.name)}</Tooltip.Content>
        </Tooltip>
      ))}
    </div>
  );
}

/** A task's icon and its colour, picked from GAIA's set. */
export default function TaskIconPicker({
  icon,
  onChange,
  emptyIcon,
}: Readonly<TaskIconPickerProps>) {
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState("");

  const isSearching = query.trim().length > 0;
  const results = useMemo(
    () => (isSearching ? searchTaskIcons(query) : TASK_ICON_CATALOG),
    [query, isSearching],
  );
  const suggested = useMemo(
    () =>
      SUGGESTED_TASK_ICONS.map((name) => TASK_ICON_MAP.get(name)).filter(
        (def): def is TaskIconDef => !!def,
      ),
    [],
  );

  const selected = icon?.name ? TASK_ICON_MAP.get(icon.name) : undefined;
  const color = icon?.color ?? DEFAULT_TASK_ICON_COLOR;

  const pickIcon = (def: TaskIconDef) => onChange({ name: def.name, color });

  return (
    <Popover
      isOpen={isOpen}
      onOpenChange={(open) => {
        setIsOpen(open);
        if (!open) setQuery("");
      }}
    >
      <GaiaButton
        isIconOnly
        variant={icon ? "picked-soft" : "tertiary"}
        shape="sm"
        aria-label={selected ? "Change icon" : "Add icon"}
        className="-mt-0.5 size-10 min-w-10 shrink-0"
        style={{ "--picked": color }}
      >
        {selected ? (
          <selected.Icon
            size={20}
            className="text-picked"
            style={{ "--picked": color }}
          />
        ) : (
          emptyIcon
        )}
      </GaiaButton>
      <Popover.Content
        placement="bottom start"
        className={overlayVariants({ className: "w-80" })}
      >
        <div className="flex w-full flex-col gap-3 p-3">
          <InputGroup className={inputVariants({ variant: "sunken" })}>
            <InputGroup.Prefix>
              <Search01Icon className="size-4 shrink-0 text-ink-faint" />
            </InputGroup.Prefix>
            <InputGroup.Input
              autoFocus
              aria-label="Search icons"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search icons..."
              className={toneVariants({ tone: "strong", className: "text-sm" })}
            />
          </InputGroup>

          <div className="flex items-center justify-between gap-1">
            {TASK_ICON_COLORS.map((swatch) => (
              <GaiaButton
                shape="pill"
                variant="picked"
                key={swatch}
                isIconOnly
                aria-label={`Use color ${swatch}`}
                isSelected={color === swatch}
                className="size-6 min-w-6 shrink-0"
                style={{ "--picked": swatch }}
                onPress={() => onChange({ name: icon?.name, color: swatch })}
              />
            ))}
          </div>

          <div className="flex max-h-64 flex-col gap-2 overflow-y-auto">
            {!isSearching && (
              <>
                <p className="text-xs font-medium text-ink-faint">Suggested</p>
                <IconGrid
                  icons={suggested}
                  selectedName={icon?.name}
                  onPick={pickIcon}
                />
                <p className="text-xs font-medium text-ink-faint">All icons</p>
              </>
            )}
            <IconGrid
              icons={results}
              selectedName={icon?.name}
              onPick={pickIcon}
            />
          </div>

          {results.length === 0 && (
            <p className="py-4 text-center text-xs text-ink-faint">
              No icons match your search
            </p>
          )}

          {selected && (
            <GaiaButton
              size="sm"
              variant="ghost"
              tone="muted"
              className="self-start"
              onPress={() => {
                onChange(undefined);
                setIsOpen(false);
              }}
            >
              Remove icon
            </GaiaButton>
          )}
        </div>
      </Popover.Content>
    </Popover>
  );
}
