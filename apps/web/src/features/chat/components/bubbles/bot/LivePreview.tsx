"use client";

import { Modal } from "@heroui/react";
import {
  EyeIcon,
  FullScreenIcon,
  SidebarRight01Icon,
  SquareArrowUpRight02Icon,
} from "@icons";
import type { LiveSurface } from "@shared/cards/browser-task";
import { surfaceVariants } from "@shared/cards/surface";
import { useState } from "react";
import { modalVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { useLiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { LiveScreen } from "./LiveScreen";
import { ShimmerText } from "./ShimmerText";

// The live browser in its own surface: the desktop expanded view is the
// right-side panel, the full-screen modal is the mobile fallback. While the
// panel shows this session the card hands the stream over (no double decode).
export function LivePreview({
  socketUrl,
  pageUrl,
  currentTask,
  onDropped,
  surface,
}: Readonly<{
  socketUrl: string;
  pageUrl: string;
  currentTask?: string;
  onDropped: () => void;
  surface: LiveSurface;
}>) {
  const [fullscreen, setFullscreen] = useState(false);
  const inPanel = surface.kind === "panel";
  // One socket: the screen renders inline OR in the modal, never both at once.
  const live = useLiveBrowser(inPanel ? null : socketUrl, false, onDropped);
  const screen = (
    <div className="overflow-hidden rounded-xl bg-inset">
      <LiveScreen live={live} interactive={false} />
    </div>
  );

  return (
    <div className={surfaceVariants({ tone: "inset", size: "sm" })}>
      <div className="mb-2 flex items-center gap-1.5 px-0.5">
        <EyeIcon className="size-3.5 text-ink-muted" />
        <span className="text-xs font-medium text-ink-body">Live preview</span>
        {surface.kind === "card" && (
          <GaiaButton
            shape="pill"
            isIconOnly
            size="sm"
            variant="ghost"
            tone="muted"
            className="ml-auto size-6 min-w-6"
            aria-label="Open in side panel"
            onPress={surface.openPanel}
          >
            <SidebarRight01Icon className="size-4" />
          </GaiaButton>
        )}
        {surface.kind === "mobile" && (
          <GaiaButton
            shape="pill"
            isIconOnly
            size="sm"
            variant="ghost"
            tone="muted"
            className="ml-auto size-6 min-w-6"
            aria-label="Full screen live preview"
            onPress={() => setFullscreen(true)}
          >
            <FullScreenIcon className="size-4" />
          </GaiaButton>
        )}
      </div>

      {inPanel ? (
        <div className="flex aspect-[8/5] w-full items-center justify-center rounded-xl bg-raised text-xs text-ink-faint">
          Streaming in the side panel
        </div>
      ) : (
        !fullscreen && screen
      )}

      {surface.kind === "card" && (
        <div className="mt-2 px-0.5">
          <GaiaButton
            shape="pill"
            size="sm"
            variant="ghost"
            tone="muted"
            inset="tight"
            className="h-7 text-xs"
            onPress={surface.openPanel}
          >
            <SidebarRight01Icon className="size-3.5" />
            Open side panel
          </GaiaButton>
        </div>
      )}
      {surface.kind === "mobile" && (
        <div className="mt-2 px-0.5">
          <LinkButton
            shape="pill"
            href={pageUrl}
            target="_blank"
            rel="noopener noreferrer"
            size="sm"
            variant="ghost"
            tone="muted"
            inset="tight"
            className="h-7 text-xs"
          >
            <SquareArrowUpRight02Icon className="size-3.5" />
            Open full browser
          </LinkButton>
        </div>
      )}

      <Modal isOpen={fullscreen} onOpenChange={setFullscreen}>
        <Modal.Backdrop>
          <Modal.Container size="full">
            <Modal.Dialog
              className={modalVariants({
                inset: "none",
                surface: "sunken",
              })}
            >
              <Modal.CloseTrigger aria-label="Close" />
              <Modal.Body className="flex flex-col gap-4 p-4 sm:p-6">
                <div className="flex min-h-0 flex-1 items-center justify-center">
                  {fullscreen && (
                    <div className="w-full max-w-6xl">{screen}</div>
                  )}
                </div>
                {currentTask && (
                  <div
                    className={surfaceVariants({
                      tone: "inset",
                      pad: "none",
                      className:
                        "mx-auto w-full max-w-6xl shrink-0 px-4 py-3 text-sm",
                    })}
                  >
                    <ShimmerText text={currentTask} />
                  </div>
                )}
              </Modal.Body>
            </Modal.Dialog>
          </Modal.Container>
        </Modal.Backdrop>
      </Modal>
    </div>
  );
}
