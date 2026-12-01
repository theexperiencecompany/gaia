import { Checkbox } from "@heroui/react";
import type { ReactNode } from "react";

interface VaultCheckboxProps {
  isSelected: boolean;
  onChange: (isSelected: boolean) => void;
  isDisabled?: boolean;
  children: ReactNode;
}

/** A vault opt-in the user ticks themselves: off until they choose it. */
export function VaultCheckbox({
  isSelected,
  onChange,
  isDisabled,
  children,
}: VaultCheckboxProps) {
  return (
    <Checkbox
      isSelected={isSelected}
      onChange={onChange}
      isDisabled={isDisabled}
    >
      <Checkbox.Content className="flex items-start gap-2">
        <Checkbox.Control>
          <Checkbox.Indicator />
        </Checkbox.Control>
        <span className="text-sm text-zinc-300">{children}</span>
      </Checkbox.Content>
    </Checkbox>
  );
}
