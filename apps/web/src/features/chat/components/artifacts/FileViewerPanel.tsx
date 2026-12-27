"use client";

import { Tabs } from "@heroui/react";
import {
  Cancel01Icon,
  CodeIcon,
  Copy01Icon,
  Download01Icon,
  File01Icon,
} from "@icons";
import { getExtension } from "@shared/cards/file-types";
import { formatFileSize } from "@shared/utils";
import dynamic from "next/dynamic";
import { useCallback, useEffect, useState, type WheelEvent } from "react";
import { usePanelDrawsClose } from "@/components/layout/sidebar/RightSidebarSlot";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { tabsVariants } from "@/components/shared/tabsVariants";
import type { ViewMode } from "@/features/chat/components/artifacts/FileViewerBody";
import {
  type FileViewerSource,
  fileViewerSourceUrl,
} from "@/features/chat/components/artifacts/fileViewerSource";
import { PREVIEWABLE_CONTENT_TYPES } from "@/features/chat/constants/files";
import { useFileText } from "@/features/chat/hooks/useFileText";
import { ShareLinkControls } from "@/features/short-links/components/ShareLinkControls";
import { copyWithFeedback } from "@/lib/clipboard";
import { cn } from "@/lib/utils";
import { useCloseRightSidebar } from "@/stores/layoutStore";

// Its viewers (markdown, code, tables) load when a file is opened, not with the composer.
const FileViewerBody = dynamic(() =>
  import("@/features/chat/components/artifacts/FileViewerBody").then(
    (module) => module.FileViewerBody,
  ),
);

const tabsStyles = tabsVariants({ variant: "solid", size: "sm" });

export interface FileViewerPanelProps {
  source: FileViewerSource;
  filename: string;
  contentType: string;
  sizeBytes?: number;
}

export default function FileViewerPanel({
  source,
  filename,
  contentType,
  sizeBytes,
}: Readonly<FileViewerPanelProps>) {
  const isImage = contentType.startsWith("image/");
  const isPdf = contentType === "application/pdf";
  const {
    text: content,
    loading,
    error,
  } = useFileText(source, !isImage && !isPdf);
  const fileUrl = fileViewerSourceUrl(source);
  const held = source.kind === "held" ? source : undefined;
  const isAwaited = held !== undefined && held.url === undefined;
  const [copied, setCopied] = useState(false);
  const closeSidebar = useCloseRightSidebar();
  const drawsClose = usePanelDrawsClose();

  const isPreviewable = PREVIEWABLE_CONTENT_TYPES.has(contentType) || isImage;

  const [viewMode, setViewMode] = useState<ViewMode>(
    isPreviewable ? "preview" : "source",
  );

  useEffect(() => {
    setViewMode(isPreviewable ? "preview" : "source");
  }, [isPreviewable]);

  const handleCopy = useCallback(async () => {
    if (content === null) return;

    if (!(await copyWithFeedback(content))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }, [content]);

  const handleDownload = useCallback(() => {
    const link = document.createElement("a");
    let objectUrl: string | null = null;
    if (isImage || content === null) {
      // Binary files (images etc.) anchor to their URL; the body was never fetched.
      link.href = fileUrl;
    } else {
      const blob = new Blob([content], { type: contentType });
      objectUrl = URL.createObjectURL(blob);
      link.href = objectUrl;
    }
    link.download = filename;
    link.rel = "noopener";
    document.body.appendChild(link);
    link.click();
    link.remove();
    if (objectUrl) URL.revokeObjectURL(objectUrl);
  }, [content, contentType, fileUrl, filename, isImage]);

  const ext = getExtension(filename).toUpperCase();
  const sizeLabel =
    sizeBytes === undefined ? "" : ` · ${formatFileSize(sizeBytes)}`;
  const isHtmlPreview = contentType === "text/html" && viewMode === "preview";

  const handleContentWheel = useCallback(
    (event: WheelEvent<HTMLDivElement>) => {
      event.stopPropagation();

      if (isHtmlPreview) {
        event.preventDefault();
        return;
      }

      const container = event.currentTarget;
      const deltaY = event.deltaY;
      const atTop = container.scrollTop <= 0;
      const atBottom =
        container.scrollTop + container.clientHeight >=
        container.scrollHeight - 1;

      if ((deltaY < 0 && atTop) || (deltaY > 0 && atBottom)) {
        event.preventDefault();
      }
    },
    [isHtmlPreview],
  );

  return (
    <div className="flex h-full min-h-0 flex-col bg-card">
      <div className="flex min-h-12 shrink-0 flex-wrap items-center gap-x-2 bg-tint px-2">
        {isPreviewable ? (
          <Tabs
            selectedKey={viewMode}
            onSelectionChange={(key) => setViewMode(key as ViewMode)}
            className={tabsStyles.base()}
          >
            <Tabs.List aria-label="View mode" className={tabsStyles.tabList()}>
              <Tabs.Tab id="preview" className={tabsStyles.tab()}>
                <div className="flex items-center gap-1.5">
                  <File01Icon size={14} />
                  <span>Preview</span>
                </div>
                <Tabs.Indicator className={tabsStyles.tabIndicator()} />
              </Tabs.Tab>
              <Tabs.Tab id="source" className={tabsStyles.tab()}>
                <div className="flex items-center gap-1.5">
                  <CodeIcon size={14} />
                  <span>Code</span>
                </div>
                <Tabs.Indicator className={tabsStyles.tabIndicator()} />
              </Tabs.Tab>
            </Tabs.List>
          </Tabs>
        ) : null}

        <p
          className={cn(
            "min-w-0 truncate text-sm text-ink",
            // Under sm the tabs and actions fill the row, so the name gets its own line.
            isPreviewable
              ? "order-last w-full flex-none pb-2 sm:order-none sm:w-auto sm:flex-1 sm:pb-0"
              : "flex-1",
          )}
        >
          {filename}
          <span className="text-ink-faint">{` · ${ext || "FILE"}${sizeLabel}`}</span>
        </p>

        <div className="ml-auto flex h-12 items-center gap-0.5">
          {copied ? (
            <span className="mr-1 text-xs text-success">Copied</span>
          ) : null}
          {source.kind === "artifact" && (
            <ShareLinkControls
              iconOnly
              target={{
                type: "workspace_file",
                conversation_id: source.conversationId,
                path: source.path,
              }}
            />
          )}
          <GaiaButton
            isIconOnly
            size="sm"
            variant="ghost"
            onPress={handleCopy}
            aria-label="Copy file"
            isDisabled={content === null}
          >
            <Copy01Icon size={16} />
          </GaiaButton>
          <GaiaButton
            isIconOnly
            size="sm"
            variant="ghost"
            onPress={handleDownload}
            aria-label="Download file"
            isDisabled={isAwaited || (!isImage && !isPdf && content === null)}
          >
            <Download01Icon size={16} />
          </GaiaButton>
          {drawsClose && (
            <GaiaButton
              isIconOnly
              size="sm"
              variant="ghost"
              onPress={closeSidebar}
              aria-label="Close preview"
            >
              <Cancel01Icon size={16} />
            </GaiaButton>
          )}
        </div>
      </div>

      <div
        className={`min-h-0 flex-1 ${isHtmlPreview ? "overflow-hidden" : "overflow-y-auto overscroll-contain"}`}
        onWheel={handleContentWheel}
      >
        <FileViewerBody
          isImage={isImage}
          isPdf={isPdf}
          pages={held?.pages}
          pageCount={held?.pageCount}
          loading={loading || isAwaited}
          error={error || (held?.hasFailed ?? false)}
          content={content}
          contentType={contentType}
          filename={filename}
          fileUrl={fileUrl}
          viewMode={viewMode}
        />
      </div>
    </div>
  );
}
