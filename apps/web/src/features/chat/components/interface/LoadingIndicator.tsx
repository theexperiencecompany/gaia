"use client";

import type { ToolProgress } from "@shared/api/generated";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { ReactNode } from "react";

import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { WorkingMascot } from "@/features/mascot/components/WorkingMascot";
import { cn } from "@/lib/utils";

interface LoadingIndicatorProps {
  loadingText: string;
  progress?: ToolProgress;
  noPadding?: boolean;
  /** Stands in for the user's GAIA (the orb in the popup). */
  spinner?: ReactNode;
}

const slideUp = {
  initial: { opacity: 0, y: 12 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -8 },
};

const TOOL_ICON = {
  size: 20,
  width: 20,
  height: 20,
  iconOnly: true,
  pulsating: true,
};

const transition = {
  duration: 0.15,
  ease: [0.32, 0.72, 0, 1] as const,
};

function formatCategoryName(category: string): string {
  return category.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

export function LoadingIndicator({
  loadingText,
  progress,
  noPadding = false,
  spinner,
}: LoadingIndicatorProps) {
  const prefix =
    progress?.show_category && progress.tool_category
      ? `${progress.integration_name || formatCategoryName(progress.tool_category)}: `
      : "";

  // The tool's own icon (e.g. take_screenshot), else its category's or app's.
  const toolIcon =
    (progress?.tool_name &&
      getToolCategoryIcon(progress.tool_name, TOOL_ICON)) ||
    (progress?.tool_category &&
      getToolCategoryIcon(
        progress.tool_category,
        TOOL_ICON,
        progress.icon_url ?? undefined,
      ));

  return (
    <m.div
      data-testid="chat-loading-row"
      className={cn(
        "flex items-center text-sm font-medium pt-2",
        spinner ? "gap-4" : "gap-3",
        !noPadding && "mt-3",
      )}
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={transition}
    >
      {spinner ? toolIcon || spinner : <WorkingMascot />}
      {!spinner && toolIcon}
      <AnimatePresence mode="wait">
        <m.span
          key={loadingText}
          variants={slideUp}
          initial="initial"
          animate="animate"
          exit="exit"
          transition={transition}
          className="animate-shine bg-size-[200%_100%] bg-clip-text text-transparent w-fit"
          style={{
            backgroundImage:
              "linear-gradient(90deg, rgb(255 255 255 / 0.3) 20%, rgb(255 255 255) 50%, rgb(255 255 255 / 0.3) 80%)",
          }}
        >
          {prefix}
          {loadingText || "GAIA is thinking..."}
        </m.span>
      </AnimatePresence>
    </m.div>
  );
}
