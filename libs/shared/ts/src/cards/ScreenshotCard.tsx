import { Box, Picture, Text } from "@card-kit";
import { ComputerIcon } from "@icons";
import type React from "react";
import type { ScreenshotCard as ScreenshotData } from "../api/generated";
import { surfaceVariants } from "./surface";

/** Fallback intrinsic size when the capture omits its dimensions. */
const FALLBACK_WIDTH = 1280;
const FALLBACK_HEIGHT = 720;

interface ScreenshotCardProps {
  screenshot_data: ScreenshotData;
}

/** Card shown when GAIA looked at the user's screen via the desktop app. */
export const ScreenshotCard: React.FC<ScreenshotCardProps> = ({
  screenshot_data,
}) => {
  if (!screenshot_data?.thumbnail) return null;

  return (
    <Box className={surfaceVariants({ className: "max-w-sm" })}>
      <Box className="mb-3 flex items-center gap-2">
        <ComputerIcon className="size-4 text-ink-muted" />
        <Text className="text-sm text-ink-muted">Looked at your screen</Text>
      </Box>
      <Picture
        src={screenshot_data.thumbnail}
        alt="Screenshot of your screen"
        width={screenshot_data.width ?? FALLBACK_WIDTH}
        height={screenshot_data.height ?? FALLBACK_HEIGHT}
        className="w-full rounded-xl"
      />
    </Box>
  );
};
