"use client";

import { Modal, ScrollShadow, Skeleton, Tooltip } from "@heroui/react";
import {
  AiWebBrowsingIcon,
  Comment01Icon,
  Delete02Icon,
  ImageNotFound01Icon,
  PlayIcon,
} from "@icons";
import { BROWSER_STATUS_META } from "@shared/cards/browser-task";
import { RecapSlideshow } from "@shared/cards/RecapSlideshow";
import { formatRelativeDate } from "@shared/utils";
import Image from "next/image";
import { useRouter } from "next/navigation";
import { type ReactNode, useState } from "react";
import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { BOT_PLATFORM_LABELS, isBotPlatform } from "@/config/botPlatforms";
import { useBrowserTasks } from "../hooks/useBrowserTasks";
import type { BrowserTask } from "../types";
import { PlatformGlyph } from "./PlatformGlyph";

// Sources whose conversation lives in this app, so we can deep-link to it.
const IN_APP_SOURCES = new Set(["web", "mobile", "desktop"]);

function MetaDot() {
  return <span className="size-[3px] rounded-full bg-zinc-600" />;
}

function TaskThumb({
  thumb,
  hasRecap,
}: Readonly<{
  thumb: string | undefined;
  hasRecap: boolean;
}>) {
  const [failed, setFailed] = useState(false);
  return (
    <div className="relative size-11 shrink-0 overflow-hidden rounded-lg bg-zinc-900 ring-1 ring-white/5">
      {thumb && !failed ? (
        <Image
          src={thumb}
          alt=""
          width={64}
          height={64}
          className="size-full object-cover"
          unoptimized
          onError={() => setFailed(true)}
        />
      ) : (
        <div className="flex size-full items-center justify-center bg-zinc-800">
          {failed ? (
            <ImageNotFound01Icon className="size-4 text-zinc-500" />
          ) : (
            <AiWebBrowsingIcon className="size-4 text-zinc-600" />
          )}
        </div>
      )}
      {hasRecap && (
        <span className="absolute inset-0 flex items-center justify-center bg-black/40 opacity-0 transition group-hover:opacity-100">
          <PlayIcon className="size-4 text-white" />
        </span>
      )}
    </div>
  );
}

function TaskMeta({ task }: Readonly<{ task: BrowserTask }>) {
  const meta = BROWSER_STATUS_META[task.status];
  const platform =
    task.source !== null && isBotPlatform(task.source) ? task.source : null;
  return (
    <div className="mt-1 flex items-center gap-1.5 text-xs text-zinc-500">
      <span className={`size-1.5 rounded-full ${meta.dot}`} />
      <span className={meta.text}>{meta.label}</span>
      {task.created_at && (
        <>
          <MetaDot />
          <span>{formatRelativeDate(task.created_at)}</span>
        </>
      )}
      {task.steps > 0 && (
        <>
          <MetaDot />
          <span>
            {task.steps} {task.steps === 1 ? "step" : "steps"}
          </span>
        </>
      )}
      {platform && (
        <>
          <MetaDot />
          <Tooltip closeDelay={0}>
            <Tooltip.Trigger>
              <span className="inline-flex">
                <PlatformGlyph platform={platform} className="size-4" />
              </span>
            </Tooltip.Trigger>
            <Tooltip.Content>
              {`This chat was on ${BOT_PLATFORM_LABELS[platform]}`}
            </Tooltip.Content>
          </Tooltip>
        </>
      )}
    </div>
  );
}

function TaskActions({
  task,
  onDelete,
  isDeleting,
}: Readonly<{
  task: BrowserTask;
  onDelete: (id: string) => void;
  isDeleting: boolean;
}>) {
  const router = useRouter();
  const canOpenChat =
    task.source !== null &&
    IN_APP_SOURCES.has(task.source) &&
    task.conversation_id.length > 0;
  return (
    <div className="flex shrink-0 items-center gap-0.5 opacity-0 transition-opacity group-hover:opacity-100">
      {canOpenChat && (
        <GaiaButton
          shape="pill"
          isIconOnly
          size="sm"
          variant="ghost"
          tone="muted"
          aria-label="Open conversation"
          onPress={() => router.push(`/c/${task.conversation_id}`)}
        >
          <Comment01Icon className="size-4" />
        </GaiaButton>
      )}
      <GaiaButton
        shape="pill"
        isIconOnly
        size="sm"
        variant="ghost"
        aria-label="Delete task"
        isPending={isDeleting}
        onPress={() => onDelete(task.id)}
      >
        {!isDeleting && <Delete02Icon className="size-4" />}
      </GaiaButton>
    </div>
  );
}

function TaskRow({
  task,
  onDelete,
  isDeleting,
}: Readonly<{
  task: BrowserTask;
  onDelete: (id: string) => void;
  isDeleting: boolean;
}>) {
  const [recapOpen, setRecapOpen] = useState(false);
  const hasRecap = task.frames.length > 0;
  const openRecap = hasRecap ? () => setRecapOpen(true) : undefined;

  return (
    <>
      <div
        className={`group flex items-center gap-3 rounded-2xl bg-zinc-800/40 p-2.5 transition-colors ${hasRecap ? "cursor-pointer hover:bg-zinc-800/80" : ""}`}
        onClick={openRecap}
        onKeyDown={openRecap && ((e) => e.key === "Enter" && openRecap())}
        role={hasRecap ? "button" : undefined}
        tabIndex={hasRecap ? 0 : undefined}
      >
        <TaskThumb thumb={task.frames[0]?.url} hasRecap={hasRecap} />
        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium text-zinc-100">
            {task.task}
          </p>
          <TaskMeta task={task} />
        </div>
        <TaskActions task={task} onDelete={onDelete} isDeleting={isDeleting} />
      </div>

      {hasRecap && (
        <Modal isOpen={recapOpen} onOpenChange={setRecapOpen}>
          <Modal.Backdrop>
            <Modal.Container>
              <Modal.Dialog
                className={modalVariants({
                  size: "2xl",
                  inset: "none",
                  className: "max-w-2xl",
                })}
              >
                <Modal.CloseTrigger aria-label="Close" />
                <RecapSlideshow
                  title={task.task}
                  enableKeyboard
                  shots={task.frames.map((f, i) => ({
                    index: i + 1,
                    url: f.url,
                    caption: f.caption,
                  }))}
                />
              </Modal.Dialog>
            </Modal.Container>
          </Modal.Backdrop>
        </Modal>
      )}
    </>
  );
}

export function BrowserTaskHistory() {
  const { tasks, isLoading, error, refetch, deleteTask, deletingId } =
    useBrowserTasks();

  let body: ReactNode;
  if (isLoading) {
    body = (
      <div className="flex flex-col gap-2">
        <Skeleton className="h-16 w-full rounded-2xl" />
        <Skeleton className="h-16 w-full rounded-2xl" />
        <Skeleton className="h-16 w-full rounded-2xl" />
      </div>
    );
  } else if (error) {
    body = (
      <div className="flex flex-col items-center gap-3 rounded-2xl bg-zinc-800/40 p-6 text-center text-sm text-zinc-400">
        <span>Couldn&apos;t load your browser tasks.</span>
        <GaiaButton
          size="sm"
          variant="default-soft"
          onPress={() => void refetch()}
        >
          Retry
        </GaiaButton>
      </div>
    );
  } else if (tasks.length === 0) {
    body = (
      <div className="flex flex-col items-center justify-center gap-3 rounded-2xl bg-zinc-800/40 p-8 text-center">
        <div className="rounded-full bg-zinc-900 p-3">
          <AiWebBrowsingIcon className="size-5 text-zinc-500" />
        </div>
        <p className="text-sm text-zinc-400">No browser tasks yet</p>
        <p className="max-w-xs text-xs text-zinc-500">
          Ask GAIA to do something on the web and it will show up here with a
          replayable recap.
        </p>
      </div>
    );
  } else {
    body = (
      <ScrollShadow className="max-h-[540px]">
        <div className="flex flex-col gap-2 pr-1">
          {tasks.map((task) => (
            <TaskRow
              key={task.id}
              task={task}
              onDelete={deleteTask}
              isDeleting={deletingId === task.id}
            />
          ))}
        </div>
      </ScrollShadow>
    );
  }

  return (
    <section>
      <h3 className="mb-3 text-sm font-semibold text-zinc-200">Task history</h3>

      {body}
    </section>
  );
}
