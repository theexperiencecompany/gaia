import { Box, Hint } from "@card-kit";
import type { ReactNode } from "react";

interface WeatherDetailItemProps {
  icon: ReactNode;
  label: string;
  value: string;
  tooltipText: string;
}

export function WeatherDetailItem({
  icon,
  label,
  value,
  tooltipText,
}: Readonly<WeatherDetailItemProps>) {
  return (
    <Box className="flex flex-col items-start rounded-xl bg-scrim/15 p-2 px-3">
      <Hint
        text={tooltipText}
        className="flex w-full flex-row items-start justify-between"
      >
        <Box className="flex flex-col">
          <Box className="w-fit text-sm text-ink-muted">{label}</Box>
          <Box className="w-fit font-medium text-ink-strong">{value}</Box>
        </Box>
        <Box>{icon}</Box>
      </Hint>
    </Box>
  );
}
