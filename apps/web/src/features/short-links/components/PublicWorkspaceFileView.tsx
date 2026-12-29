"use client";

import { Download01Icon, File01Icon, LinkSquare02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { formatFileSize } from "@shared/utils";
import Image from "next/image";
import type { ReactNode } from "react";
import { AgentHtmlFrame } from "@/components/shared/AgentHtmlFrame";
import { LinkButton } from "@/components/shared/LinkButton";
import { FileContentRenderer } from "@/features/chat/components/artifacts/FileViewerBody";
import { PREVIEWABLE_CONTENT_TYPES } from "@/features/chat/constants/files";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import type {
  LinkContent,
  PublicWorkspaceFile,
} from "@/types/features/shortLinkTypes";

import { linkDownloadUrl } from "../api/linkViewerApi";
import { useLinkContentUrl } from "../hooks/useLinkContentUrl";
import type { LinkViewProps } from "../types";

// A shared file's HTML is shown as its source, never as a srcDoc frame on this
// origin: active HTML runs only from the isolated content origin.
const HTML_CONTENT_TYPE = "text/html";

const FRAME_CLASS = "block h-[75dvh] w-full bg-sheet";

function FramedContent({
  slug,
  filename,
  content,
}: Readonly<{
  slug: string;
  filename: string;
  content: LinkContent;
}>) {
  const { url, failed, onLoad, onError } = useLinkContentUrl(slug);

  if (failed) return <MetadataCard message="This file couldn't be loaded." />;
  if (!url) {
    return (
      <div className="flex h-[75dvh] items-center justify-center">
        <MascotSpinner />
      </div>
    );
  }

  switch (content.render) {
    case "frame_active":
      return (
        <AgentHtmlFrame
          trust="page"
          title={filename}
          src={url}
          allow=""
          loading="lazy"
          className={FRAME_CLASS}
          onLoad={onLoad}
          onError={onError}
        />
      );
    case "image":
    case "image_svg":
      return (
        <div className="flex items-center justify-center bg-sunken p-4">
          <Image
            src={url}
            alt={filename}
            width={1200}
            height={900}
            sizes="100vw"
            unoptimized
            referrerPolicy="no-referrer"
            className="h-auto max-h-[75dvh] w-auto max-w-full object-contain"
            onLoad={onLoad}
            onError={onError}
          />
        </div>
      );
    case "media":
      return content.mime.startsWith("audio/") ? (
        <div className="p-4">
          <audio
            src={url}
            controls
            className="w-full"
            onLoadedData={onLoad}
            onError={onError}
          >
            <track kind="captions" />
          </audio>
        </div>
      ) : (
        <video
          src={url}
          controls
          className="max-h-[75dvh] w-full bg-void"
          onLoadedData={onLoad}
          onError={onError}
        >
          <track kind="captions" />
        </video>
      );
    case "pdf":
      // Browsers refuse to render a PDF in a sandboxed frame; the content origin isolates it.
      return (
        <div className="flex flex-col">
          <div className="flex justify-end p-2">
            <LinkButton
              href={url}
              referrerPolicy="no-referrer"
              size="sm"
              variant="default-soft"
            >
              <LinkSquare02Icon className="size-4" />
              Open
            </LinkButton>
          </div>
          <iframe
            title={filename}
            src={url}
            referrerPolicy="no-referrer"
            className={FRAME_CLASS}
            onLoad={onLoad}
            onError={onError}
          />
        </div>
      );
    default:
      return <MetadataCard message={CANNOT_PREVIEW} />;
  }
}

const CANNOT_PREVIEW =
  "This file can't be previewed here. Download it to open it.";
const CANNOT_OPEN = "This file can't be opened from this link.";

function MetadataCard({ message }: Readonly<{ message: string }>) {
  return (
    <div className="flex flex-col items-center gap-2 p-10 text-center">
      <File01Icon size={24} className="text-ink-faint" />
      <p className="text-sm text-ink-muted">{message}</p>
    </div>
  );
}

function TextContent({
  view,
  text,
}: Readonly<{
  view: PublicWorkspaceFile;
  text: string;
}>) {
  const preview =
    view.content_type !== HTML_CONTENT_TYPE &&
    PREVIEWABLE_CONTENT_TYPES.has(view.content_type);
  return (
    <div className="py-2">
      <FileContentRenderer
        content={text}
        contentType={view.content_type}
        filename={view.filename}
        viewMode={preview ? "preview" : "source"}
      />
    </div>
  );
}

/**
 * A shared file under a fixed GAIA bar the file cannot cover: framed from the
 * content origin by its render mode, shown as text when the page renders it
 * itself, or described when it can only be downloaded.
 */
export function PublicWorkspaceFileView({
  slug,
  view,
  content,
  downloadable,
  reportAction,
}: Readonly<LinkViewProps<"workspace_file">>) {
  let filePreview: ReactNode;
  if (content) {
    filePreview = (
      <FramedContent slug={slug} filename={view.filename} content={content} />
    );
  } else if (view.text !== null) {
    filePreview = <TextContent view={view} text={view.text} />;
  } else {
    filePreview = (
      <MetadataCard message={downloadable ? CANNOT_PREVIEW : CANNOT_OPEN} />
    );
  }

  return (
    <article className="flex flex-col gap-3">
      <header
        className={surfaceVariants({
          pad: "none",
          className:
            "sticky top-0 z-10 flex items-center justify-between gap-4 px-4 py-3",
        })}
      >
        <div className="min-w-0">
          <h1 className="truncate text-base font-medium text-ink-strong">
            {view.filename}
          </h1>
          <p className="flex gap-2 text-xs text-ink-faint">
            <span>{formatFileSize(view.size_bytes)}</span>
            <span>Made with GAIA</span>
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {reportAction}
          {downloadable && (
            <LinkButton
              href={linkDownloadUrl(slug)}
              referrerPolicy="no-referrer"
              size="sm"
              variant="default-soft"
            >
              <Download01Icon className="size-4" />
              Download
            </LinkButton>
          )}
        </div>
      </header>
      <div className="overflow-hidden rounded-2xl bg-card">{filePreview}</div>
    </article>
  );
}
