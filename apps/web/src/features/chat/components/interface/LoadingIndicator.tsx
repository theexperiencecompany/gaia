"use client";

import type { ToolProgress } from "@shared/api/generated";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import type { ReactNode } from "react";

import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

interface LoadingIndicatorProps {
  loadingText: string;
  progress?: ToolProgress;
  /** Shown while no tool has an icon of its own. */
  spinner: ReactNode;
}

const slideUp = {
  initial: { opacity: 0, y: 12 },
  animate: { opacity: 1, y: 0 },
  exit: { opacity: 0, y: -8 },
};

const transition = {
  duration: 0.15,
  ease: [0.32, 0.72, 0, 1] as const,
};

function formatCategoryName(category: string): string {
  return category.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

/** The desktop popup's loading line. */
export function LoadingIndicator({
  loadingText,
  progress,
  spinner,
}: Readonly<LoadingIndicatorProps>) {
  const prefix =
    progress?.show_category && progress.tool_category
      ? `${progress.integration_name || formatCategoryName(progress.tool_category)}: `
      : "";

  return (
    <m.div
      data-testid="chat-loading-row"
      className="flex items-center gap-4 pt-2 text-sm font-medium"
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={transition}
    >
      {/* Per-tool icon first (e.g. take_screenshot), then the category
          icon, then the spinner. */}
      {(progress?.tool_name &&
        getToolCategoryIcon(progress.tool_name, {
          size: 20,
          width: 20,
          height: 20,
          iconOnly: true,
          pulsating: true,
        })) ||
        (progress?.tool_category &&
          getToolCategoryIcon(
            progress.tool_category,
            {
              size: 20,
              width: 20,
              height: 20,
              iconOnly: true,
              pulsating: true,
            },
            progress.icon_url ?? undefined,
          )) ||
        spinner}
      <AnimatePresence mode="wait">
        <m.span
          key={loadingText}
          variants={slideUp}
          initial="initial"
          animate="animate"
          exit="exit"
          transition={transition}
          className="text-shimmer w-fit"
        >
          {prefix}
          {loadingText || "GAIA is thinking..."}
        </m.span>
      </AnimatePresence>
    </m.div>
  );
}
