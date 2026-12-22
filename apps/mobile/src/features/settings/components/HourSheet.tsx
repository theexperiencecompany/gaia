import { formatHour } from "@gaia/shared/utils";
import { ChoiceSheet } from "./ChoiceSheet";

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

interface HourSheetProps {
  title: string;
  isOpen: boolean;
  selected: number;
  /** A window's other end, which would leave it spanning no hours. */
  excluded?: number;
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
    <ChoiceSheet
      title={title}
      isOpen={isOpen}
      selected={selected}
      choices={HOURS.filter((hour) => hour !== excluded).map((hour) => ({
        value: hour,
        label: formatHour(hour),
      }))}
      onSelect={onSelect}
      onClose={onClose}
    />
  );
}
