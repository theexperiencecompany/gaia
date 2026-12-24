import { Box, Chip, chipVariants, Spinner } from "@card-kit";
import { BROWSER_STATUS_META, type BrowserCardPhase } from "./browser-task";

/** A browser card's status as the chat card and the side panel both show it. */
export function BrowserStatusChip({
  phase,
}: Readonly<{
  phase: Pick<BrowserCardPhase, "status" | "working">;
}>) {
  const { label, color } = BROWSER_STATUS_META[phase.status];
  return (
    <Box className="flex items-center gap-1.5">
      {phase.working && <Spinner size="sm" color="accent" />}
      <Chip
        size="sm"
        variant="soft"
        color={color === "primary" ? "accent" : color}
        className={phase.working ? chipVariants({ hue: "brand" }) : undefined}
      >
        {label}
      </Chip>
    </Box>
  );
}
