import { Switch } from "@heroui/react";
import type { ReactNode } from "react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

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
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button type="button" className={className} aria-label={label}>
          {children}
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="end"
        className="w-40 border-zinc-700 bg-zinc-800 text-white"
      >
        <DropdownMenuLabel>{title}</DropdownMenuLabel>
        <DropdownMenuSeparator className="bg-zinc-700" />
        <div className="px-2 py-2">
          <div className="flex items-center justify-between">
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
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
