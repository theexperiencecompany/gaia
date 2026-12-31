import { Popover, Separator, Switch } from "@heroui/react";
import type { ReactNode } from "react";

interface OptionToggleProps {
  "aria-label": string;
  title: string;
  /** The labels either side of the switch. */
  options: readonly [string, string];
  isSelected: boolean;
  onChange: (isSelected: boolean) => void;
  className?: string;
  children: ReactNode;
}

/** A two-way setting behind an icon: a menu with a switch here, a direct tap on the phone. */
export function OptionToggle({
  "aria-label": label,
  title,
  options,
  isSelected,
  onChange,
  className,
  children,
}: Readonly<OptionToggleProps>) {
  return (
    <Popover>
      <Popover.Trigger>
        <button type="button" className={className} aria-label={label}>
          {children}
        </button>
      </Popover.Trigger>
      <Popover.Content placement="bottom end" className="w-44">
        <Popover.Dialog>
          <div className="px-1.5 pb-1.5 text-xs font-medium text-ink-muted">
            {title}
          </div>
          <Separator />
          <div className="px-1.5 pt-2">
            <div className="flex items-center justify-between gap-2">
              <span className="text-sm">{options[0]}</span>
              <Switch isSelected={isSelected} onChange={onChange}>
                <Switch.Content>
                  <Switch.Control>
                    <Switch.Thumb />
                  </Switch.Control>
                </Switch.Content>
              </Switch>
              <span className="text-sm">{options[1]}</span>
            </div>
          </div>
        </Popover.Dialog>
      </Popover.Content>
    </Popover>
  );
}
