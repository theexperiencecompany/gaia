import { InputGroup, Popover, Tooltip } from "@heroui/react";
import { PlusSignIcon, Search01Icon } from "@icons";
import { type ReactNode, useMemo, useState } from "react";
import { type Control, useController } from "react-hook-form";
import {
  inputVariants,
  overlayVariants,
} from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { toneVariants } from "@/components/shared/tone";
import { cn } from "@/lib/utils";
import {
  searchWorkflowIcons,
  WORKFLOW_ICON_CATALOG,
  WORKFLOW_ICON_MAP,
  WORKFLOW_SUGGESTED_ICONS,
  type WorkflowIconDef,
  workflowIconLabel,
} from "../../constants/workflowIconCatalog";
import {
  DEFAULT_WORKFLOW_ICON_COLOR,
  WORKFLOW_ICON_BG_ALPHA,
  WORKFLOW_ICON_COLORS,
} from "../../constants/workflowIconStyle";
import type { WorkflowFormData } from "../../schemas/workflowFormSchema";

interface WorkflowIconPickerProps {
  control: Control<WorkflowFormData>;
  isReadOnly?: boolean;
  /** What the tile shows until an icon is chosen, instead of a plus. */
  emptyIcon?: ReactNode;
}

interface IconGridProps {
  icons: WorkflowIconDef[];
  selectedName: string | null | undefined;
  onPick: (def: WorkflowIconDef) => void;
}

function IconGrid({ icons, selectedName, onPick }: IconGridProps) {
  return (
    <div className="grid grid-cols-8 gap-1">
      {icons.map((def) => (
        <Tooltip key={def.name} delay={300} closeDelay={0}>
          <GaiaButton
            isIconOnly
            size="sm"
            variant={selectedName === def.name ? "default-solid" : "ghost"}
            tone="dim"
            aria-label={workflowIconLabel(def.name)}
            onPress={() => onPick(def)}
          >
            <def.Icon size={18} />
          </GaiaButton>
          <Tooltip.Content>{workflowIconLabel(def.name)}</Tooltip.Content>
        </Tooltip>
      ))}
    </div>
  );
}

export default function WorkflowIconPicker({
  control,
  isReadOnly = false,
  emptyIcon,
}: WorkflowIconPickerProps) {
  const { field: iconField } = useController({ control, name: "icon" });
  const { field: colorField } = useController({ control, name: "icon_color" });
  const [isOpen, setIsOpen] = useState(false);
  const [query, setQuery] = useState("");

  const isSearching = query.trim().length > 0;
  const results = useMemo(
    () => (isSearching ? searchWorkflowIcons(query) : WORKFLOW_ICON_CATALOG),
    [query, isSearching],
  );
  const suggested = useMemo(
    () =>
      WORKFLOW_SUGGESTED_ICONS.map((name) =>
        WORKFLOW_ICON_MAP.get(name),
      ).filter((def): def is WorkflowIconDef => !!def),
    [],
  );

  const selected = iconField.value
    ? WORKFLOW_ICON_MAP.get(iconField.value)
    : undefined;
  const color = colorField.value ?? DEFAULT_WORKFLOW_ICON_COLOR;
  const tintedBg = { backgroundColor: `${color}${WORKFLOW_ICON_BG_ALPHA}` };

  const isTinted = Boolean(selected ?? colorField.value);

  const pickIcon = (def: WorkflowIconDef) => {
    iconField.onChange(def.name);
    if (!colorField.value) {
      colorField.onChange(DEFAULT_WORKFLOW_ICON_COLOR);
    }
  };

  if (isReadOnly) {
    if (!selected) return null;
    return (
      <div
        className="-mt-0.5 flex size-10 shrink-0 items-center justify-center rounded-lg"
        style={tintedBg}
      >
        <selected.Icon size={20} style={{ color }} />
      </div>
    );
  }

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
        variant={isTinted ? "default-soft" : "tertiary"}
        shape="sm"
        aria-label={selected ? "Change workflow icon" : "Add workflow icon"}
        className="-mt-0.5 size-10 min-w-10 shrink-0"
        style={isTinted ? tintedBg : undefined}
      >
        {selected ? (
          <selected.Icon size={20} style={{ color }} />
        ) : (
          (emptyIcon ?? <PlusSignIcon className="size-5 text-zinc-500" />)
        )}
      </GaiaButton>
      <Popover.Content
        placement="bottom start"
        className={overlayVariants({ surface: "raised", className: "w-80" })}
      >
        <div className="flex w-full flex-col gap-3 p-3">
          <InputGroup className={inputVariants({ variant: "sunken" })}>
            <InputGroup.Prefix>
              <Search01Icon className="size-4 shrink-0 text-zinc-500" />
            </InputGroup.Prefix>
            <InputGroup.Input
              autoFocus
              aria-label="Search icons"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search icons..."
              className={toneVariants({ tone: "white", className: "text-sm" })}
            />
          </InputGroup>

          <div className="flex items-center justify-between gap-1">
            {WORKFLOW_ICON_COLORS.map((swatch) => (
              <GaiaButton
                shape="pill"
                variant="default-solid"
                key={swatch}
                isIconOnly
                aria-label={`Use color ${swatch}`}
                className={cn(
                  "size-6 min-w-6 shrink-0",
                  color === swatch &&
                    "ring-2 ring-white/80 ring-offset-2 ring-offset-zinc-800",
                )}
                style={{ backgroundColor: swatch }}
                onPress={() => colorField.onChange(swatch)}
              />
            ))}
          </div>

          <div className="flex max-h-64 flex-col gap-2 overflow-y-auto">
            {!isSearching && (
              <>
                <p className="text-xs font-medium text-zinc-500">Suggested</p>
                <IconGrid
                  icons={suggested}
                  selectedName={iconField.value}
                  onPick={pickIcon}
                />
                <p className="text-xs font-medium text-zinc-500">All icons</p>
              </>
            )}
            <IconGrid
              icons={results}
              selectedName={iconField.value}
              onPick={pickIcon}
            />
          </div>

          {results.length === 0 && (
            <p className="py-4 text-center text-xs text-zinc-500">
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
                iconField.onChange(null);
                colorField.onChange(null);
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
