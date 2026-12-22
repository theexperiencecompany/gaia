import { formatHour } from "@gaia/shared/utils";
import { Sheet } from "@/components/card-kit/sheet";
import { Tick02Icon } from "@/components/icons";
import { SettingsGroup } from "./SettingsGroup";
import { SettingsRow } from "./SettingsRow";

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

interface HourSheetProps {
  title: string;
  isOpen: boolean;
  selected: number;
  /** The window's other end, which would leave it spanning no hours. */
  excluded: number;
  onSelect: (hour: number) => void;
  onClose: () => void;
}

export function HourSheet({
  title,
  isOpen,
  selected,
  excluded,
  onSelect,
  onClose,
}: HourSheetProps) {
  return (
    <Sheet title={title} isOpen={isOpen} onClose={onClose}>
      <SettingsGroup>
        {HOURS.filter((hour) => hour !== excluded).map((hour) => (
          <SettingsRow
            key={hour}
            label={formatHour(hour)}
            trailing={
              hour === selected ? (
                <Tick02Icon size={18} className="text-accent" />
              ) : null
            }
            onPress={() => {
              onSelect(hour);
              onClose();
            }}
          />
        ))}
      </SettingsGroup>
    </Sheet>
  );
}
