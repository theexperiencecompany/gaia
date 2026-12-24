"use client";

import { Chip } from "@heroui/react";
import {
  ArrowRight02Icon,
  PlayIcon,
  TimeScheduleIcon,
  UserGroupIcon,
  ZapIcon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IconTile } from "@/components/shared/IconTile";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";
import {
  DEMO_COMMUNITY_WORKFLOWS,
  DEMO_USER_WORKFLOWS,
} from "./workflowsDemoConstants";

function DemoWorkflowIcons({
  steps,
  iconSize = 25,
  maxIcons = 3,
}: Readonly<{
  steps: Array<{ category: string }>;
  iconSize?: number;
  maxIcons?: number;
}>) {
  const categories = [...new Set(steps.map((s) => s.category))];
  const displayIcons = categories.slice(0, maxIcons);

  return (
    <div className="flex min-h-8 items-center -space-x-1.5">
      {displayIcons.map((category, index) => (
        <div
          key={category}
          className="relative flex min-w-8 items-center justify-center"
          style={{
            rotate:
              displayIcons.length > 1
                ? index % 2 === 0
                  ? "8deg"
                  : "-8deg"
                : "0deg",
            zIndex: index,
          }}
        >
          {getToolCategoryIcon(category, {
            width: iconSize,
            height: iconSize,
          })}
        </div>
      ))}
      {categories.length > maxIcons && (
        <div
          className="z-0 flex items-center justify-center rounded-lg bg-control text-ink-muted"
          style={{
            width: iconSize + 7,
            height: iconSize + 7,
            minWidth: iconSize + 7,
          }}
        >
          +{categories.length - maxIcons}
        </div>
      )}
    </div>
  );
}

function DemoWorkflowCard({
  title,
  description,
  steps,
  activated,
  totalExecutions,
  triggerLabel,
  variant = "user",
  creatorName,
}: Readonly<{
  title: string;
  description: string;
  steps: Array<{ category: string; title?: string }>;
  activated?: boolean;
  totalExecutions?: number;
  triggerLabel?: string;
  variant?: "user" | "community";
  creatorName?: string;
}>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        className:
          "group relative z-1 flex h-full min-h-fit w-full flex-col gap-2 transition-all select-none cursor-pointer hover:bg-card-hover",
      })}
    >
      <div className="flex items-start justify-between">
        <div className="flex items-center gap-2">
          <DemoWorkflowIcons steps={steps} iconSize={25} maxIcons={3} />
        </div>
        {variant === "user" && activated !== undefined && (
          <Chip
            color={activated ? "success" : "danger"}
            variant="soft"
            size="sm"
          >
            {activated ? "Activated" : "Deactivated"}
          </Chip>
        )}
      </div>

      <div>
        <h3 className="line-clamp-2 text-lg font-medium">{title}</h3>
        <div className="mt-1 line-clamp-2 min-h-8 flex-1 text-xs text-ink-faint">
          {description}
        </div>
      </div>

      <div className="mt-auto">
        <div className="mt-1 flex items-center justify-between gap-2">
          <div className="space-y-1">
            {variant === "user" && triggerLabel && (
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex items-center gap-1 text-xs text-ink-faint">
                  <TimeScheduleIcon width={14} height={14} />
                  <span>{triggerLabel}</span>
                </div>
              </div>
            )}
            {totalExecutions !== undefined && totalExecutions > 0 && (
              <div className="flex items-center gap-1 text-xs text-ink-faint">
                <PlayIcon
                  width={15}
                  height={15}
                  className="w-4 text-ink-faint"
                />
                <span className="text-nowrap">
                  {totalExecutions >= 1000
                    ? `${(totalExecutions / 1000).toFixed(1)}k`
                    : totalExecutions}{" "}
                  runs
                </span>
              </div>
            )}
          </div>

          <div className="flex items-center gap-3">
            {variant === "community" && creatorName && (
              <div className="flex h-7 w-7 items-center justify-center rounded-full bg-control text-xs font-medium text-ink-body">
                {creatorName.charAt(0)}
              </div>
            )}
            {variant === "user" ? (
              <GaiaButton
                size="sm"
                shape="md"
                variant="accent-soft"
                tone="accent"
                className="font-medium"
              >
                Run
              </GaiaButton>
            ) : (
              <GaiaButton
                size="sm"
                shape="md"
                variant="primary"
                className="font-medium"
              >
                Create
                <ZapIcon width={16} height={16} />
              </GaiaButton>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

export default function DemoWorkflowsView() {
  return (
    <div className="space-y-8 overflow-y-auto p-4 sm:p-6 md:p-8">
      {/* Community Banner */}
      <div className="mb-6">
        <div className="relative overflow-hidden rounded-3xl bg-panel">
          <div className="relative z-10 flex items-center justify-between gap-6 p-4">
            <div className="flex items-center gap-4">
              <IconTile tone="accent" size="md">
                <UserGroupIcon className="h-6 w-6 text-accent" />
              </IconTile>
              <div>
                <h3 className="text-lg font-medium text-ink-strong">
                  Explore the Community
                </h3>
                <p className="text-sm text-ink-muted">
                  Discover community workflows or publish your own for others to
                  use.
                </p>
              </div>
            </div>
            <div className="flex shrink-0 gap-3">
              <GaiaButton variant="default-soft" size="sm">
                Browse Use Cases
                <ArrowRight02Icon className="h-4 w-4" />
              </GaiaButton>
              <GaiaButton size="sm" variant="primary">
                <ZapIcon className="h-4 w-4" />
                Create New Workflow
              </GaiaButton>
            </div>
          </div>
        </div>
      </div>

      {/* User Workflows Grid */}
      <div className="flex flex-col gap-6">
        <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {DEMO_USER_WORKFLOWS.map((wf) => (
            <DemoWorkflowCard
              key={wf.id}
              title={wf.title}
              description={wf.description}
              steps={wf.steps}
              activated={wf.activated}
              totalExecutions={wf.total_executions}
              triggerLabel={wf.trigger_label}
              variant="user"
            />
          ))}
        </div>
      </div>

      {/* Community Workflows Section */}
      <div className="mt-12 flex flex-col gap-3">
        <div className="flex flex-col space-y-1">
          <div className="flex items-center gap-2">
            <h2 className="text-2xl font-medium text-ink">
              Community Workflows
            </h2>
            <span className="rounded-full bg-card px-2.5 py-0.5 text-sm font-medium text-ink-muted">
              {DEMO_COMMUNITY_WORKFLOWS.length}
            </span>
          </div>
          <p className="font-light text-ink-faint">
            Check out what others have built and grab anything that looks
            useful!
          </p>
        </div>
        <div className="grid grid-cols-1 gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {DEMO_COMMUNITY_WORKFLOWS.map((wf) => (
            <DemoWorkflowCard
              key={wf.id}
              title={wf.title}
              description={wf.description}
              steps={wf.steps}
              totalExecutions={wf.total_executions}
              variant="community"
              creatorName={wf.creator.name}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
