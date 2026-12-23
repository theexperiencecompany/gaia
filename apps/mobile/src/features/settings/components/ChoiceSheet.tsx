import { Sheet } from "@/components/card-kit/sheet";
import { Tick02Icon } from "@/components/icons";
import { SettingsGroup } from "./SettingsGroup";
import { SettingsRow } from "./SettingsRow";

interface Choice<Value> {
  value: Value;
  label: string;
  hint?: string;
}

interface ChoiceSheetProps<Value> {
  title: string;
  isOpen: boolean;
  choices: readonly Choice<Value>[];
  selected: Value | undefined;
  onSelect: (value: Value) => void;
  onClose: () => void;
}

/** One pick from a list, ticked, in the system's page sheet. */
export function ChoiceSheet<Value extends string | number>({
  title,
  isOpen,
  choices,
  selected,
  onSelect,
  onClose,
}: ChoiceSheetProps<Value>) {
  return (
    <Sheet title={title} isOpen={isOpen} onClose={onClose}>
      <SettingsGroup>
        {choices.map(({ value, label, hint }) => (
          <SettingsRow
            key={value}
            label={label}
            detail={hint}
            trailing={
              value === selected ? (
                <Tick02Icon size={18} className="text-accent" />
              ) : null
            }
            onPress={() => {
              onSelect(value);
              onClose();
            }}
          />
        ))}
      </SettingsGroup>
    </Sheet>
  );
}
