"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { formatToolName } from "@shared/utils";
import { AnimatePresence } from "motion/react";
import * as m from "motion/react-m";
import { useState } from "react";
import { Press } from "@/components/card-kit/press";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import { iconTilt } from "@/utils/iconTilt";

interface Tool {
  name: string;
  category: string;
}

interface ToolsListProps {
  tools: Tool[];
}

export default function ToolsList({ tools }: Readonly<ToolsListProps>) {
  const [isExpanded, setIsExpanded] = useState(false);

  if (!tools || tools.length === 0) return null;

  const toggleExpanded = () => {
    setIsExpanded((prev) => !prev);
  };

  const uniqueTools = Array.from(
    new Map(tools.map((tool) => [tool.category, tool])).values(),
  );

  const displayIcons = uniqueTools.slice(0, 3);
  return (
    <Press className="inline-block" onPress={toggleExpanded}>
      <AnimatePresence mode="wait">
        {!isExpanded ? (
          // Collapsed state - single card showing count and icons
          <m.div
            key="collapsed"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.15 }}
            className={surfaceVariants({
              tone: "panel",
              pad: "none",
              className:
                "rounded-4xl flex h-13 cursor-pointer items-center gap-2.5 px-4 py-2 transition-colors hover:bg-tint",
            })}
          >
            <div className="flex min-h-8 items-center -space-x-1.5">
              {displayIcons.map((t, i) => {
                // The collapsed card sits in the use case's header, in the first viewport.
                const Icon = getToolCategoryIcon(t.category, {
                  width: 25,
                  height: 25,
                  loading: "eager",
                });
                return (
                  <div
                    key={t.name}
                    className="relative flex min-w-8 items-center justify-center"
                    style={{
                      rotate: iconTilt(i, displayIcons.length),
                      zIndex: i,
                    }}
                  >
                    {Icon}
                  </div>
                );
              })}
            </div>
            <span className="text-sm font-medium whitespace-nowrap text-foreground">
              {tools.length} {tools.length === 1 ? "Tool" : "Tools"}
            </span>
          </m.div>
        ) : (
          // Expanded state - stacked list of all tools
          <m.div
            key="expanded"
            layout
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="flex min-w-60 flex-col gap-2"
          >
            {tools.map((tool, index) => {
              const IconComponent = getToolCategoryIcon(tool.category, {
                width: 25,
                height: 25,
              });

              return (
                <m.div
                  key={tool.name}
                  initial={{ opacity: 0, y: -10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ delay: index * 0.05 }}
                  className={surfaceVariants({
                    tone: "panel",
                    pad: "none",
                    className:
                      "rounded-4xl cursor-pointer px-4 py-2 transition-colors hover:bg-tint",
                  })}
                >
                  <div className="flex items-center gap-2">
                    {IconComponent}
                    <span className="text-sm text-foreground">
                      {formatToolName(tool.name)}
                    </span>
                  </div>
                </m.div>
              );
            })}
          </m.div>
        )}
      </AnimatePresence>
    </Press>
  );
}
