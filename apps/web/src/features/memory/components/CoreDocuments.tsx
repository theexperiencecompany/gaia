"use client";

import { Separator, Skeleton, Tabs, TextArea } from "@heroui/react";
import { FileEmpty02Icon, PencilEdit02Icon } from "@icons";
import type { MemoryDocType, MemoryDocument } from "@shared/api/generated";
import { CORE_DOCUMENTS } from "@shared/cards/core-documents";
import { surfaceVariants } from "@shared/cards/surface";
import { formatDistanceToNow } from "date-fns";
import { type ReactNode, useEffect, useState, useTransition } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { separatorVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { memoryApi } from "@/features/memory/api/memoryApi";
import { MemoryEmptyState } from "@/features/memory/components/MemoryEmptyState";
import { toast } from "@/lib/toast";

const MARKDOWN_COMPONENTS: Components = {
  h1: ({ children }) => (
    <h1 className="mt-4 mb-2 text-base font-semibold text-ink-strong first:mt-0">
      {children}
    </h1>
  ),
  h2: ({ children }) => (
    <h2 className="mt-4 mb-2 text-sm font-semibold text-ink-strong first:mt-0">
      {children}
    </h2>
  ),
  h3: ({ children }) => (
    <h3 className="mt-3 mb-1 text-sm font-medium text-ink-strong first:mt-0">
      {children}
    </h3>
  ),
  p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
  ul: ({ children }) => (
    <ul className="mb-2 list-disc space-y-1 pl-5">{children}</ul>
  ),
  ol: ({ children }) => (
    <ol className="mb-2 list-decimal space-y-1 pl-5">{children}</ol>
  ),
  li: ({ children }) => <li>{children}</li>,
  strong: ({ children }) => (
    <strong className="font-semibold text-ink">{children}</strong>
  ),
  code: ({ children }) => (
    <code className="rounded bg-panel px-1 py-0.5 font-mono text-xs">
      {children}
    </code>
  ),
};

export function CoreDocuments() {
  const [documents, setDocuments] = useState<MemoryDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedDocType, setSelectedDocType] =
    useState<MemoryDocType>("user_md");
  const [draft, setDraft] = useState<string | null>(null);
  const [isSaving, startSaving] = useTransition();

  useEffect(() => {
    let cancelled = false;
    const fetchDocuments = async () => {
      try {
        const response = await memoryApi.getDocuments();
        if (!cancelled) setDocuments(response.documents ?? []);
      } catch {
        if (!cancelled) setDocuments([]);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    void fetchDocuments();
    return () => {
      cancelled = true;
    };
  }, []);

  const meta = CORE_DOCUMENTS.find((doc) => doc.docType === selectedDocType);
  const document = documents.find((doc) => doc.doc_type === selectedDocType);

  const handleSave = () => {
    if (draft === null) return;
    const content = draft;

    startSaving(async () => {
      try {
        const updated = await memoryApi.updateDocument(
          selectedDocType,
          content,
        );
        setDocuments((previous) => {
          const rest = previous.filter(
            (doc) => doc.doc_type !== selectedDocType,
          );
          return [...rest, updated];
        });
        setDraft(null);
        toast.success("Document saved");
      } catch {
        toast.error("Failed to save document");
      }
    });
  };

  if (loading) {
    return (
      <div className="space-y-3">
        <Skeleton className="h-9 w-2/3 rounded-xl" />
        <Skeleton className="h-64 w-full rounded-2xl" />
      </div>
    );
  }

  let documentContent: ReactNode;
  if (draft !== null) {
    documentContent = (
      <div className="space-y-3">
        <TextArea
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          className="min-h-48"
          autoFocus
        />
        <div className="flex justify-end gap-2">
          <GaiaButton
            size="sm"
            shape="md"
            variant="ghost"
            onPress={() => setDraft(null)}
          >
            Cancel
          </GaiaButton>
          <GaiaButton
            size="sm"
            shape="md"
            onPress={handleSave}
            isPending={isSaving}
            variant="primary"
          >
            Save
          </GaiaButton>
        </div>
      </div>
    );
  } else if (document) {
    documentContent = <DocumentMarkdown content={document.content} />;
  } else {
    documentContent = (
      <MemoryEmptyState
        icon={FileEmpty02Icon}
        title="GAIA hasn't written this document yet"
        description="It fills in automatically as GAIA learns about you"
      />
    );
  }

  return (
    <div className="space-y-3">
      {/* Inner doc tabs — same variant/size as the main memory tabs */}
      <Tabs
        className={shapeVariants({ shape: "pill" })}
        variant="primary"
        selectedKey={selectedDocType}
        onSelectionChange={(key) => {
          setSelectedDocType(key as MemoryDocType);
          setDraft(null);
        }}
      >
        <Tabs.ListContainer>
          <Tabs.List aria-label="Core documents">
            {CORE_DOCUMENTS.map((doc) => (
              <Tabs.Tab key={doc.docType} id={doc.docType}>
                {doc.fileName}
                <Tabs.Indicator />
              </Tabs.Tab>
            ))}
          </Tabs.List>
        </Tabs.ListContainer>
      </Tabs>

      <div className={surfaceVariants({ pad: "none", className: "px-5 py-4" })}>
        {/* Description row */}
        {meta?.description && (
          <p className="text-sm text-ink-body">{meta.description}</p>
        )}

        {/* Meta row — version + updated timestamp, separated by divider */}
        {document && (
          <>
            <Separator
              className={separatorVariants({
                surface: "raised",
                className: "my-3",
              })}
            />
            <div className="flex items-center justify-between gap-3">
              <p className="flex items-center gap-1.5 text-xs text-ink-faint">
                <span>v{document.version}</span>
                <span className="size-0.5 rounded-full bg-ink-ghost" />
                <span>
                  updated{" "}
                  {formatDistanceToNow(new Date(document.updated_at), {
                    addSuffix: true,
                  })}
                </span>
              </p>
              {draft === null && (
                <GaiaButton
                  size="sm"
                  shape="md"
                  variant="default-soft"
                  className="shrink-0"
                  onPress={() => setDraft(document.content)}
                >
                  <PencilEdit02Icon className="size-4" />
                  Edit
                </GaiaButton>
              )}
            </div>
          </>
        )}

        {/* No document yet — show edit button in description area */}
        {!document && draft === null && <div className="mt-3" />}

        <div className={document || draft !== null ? "mt-4" : "mt-2"}>
          {documentContent}
        </div>
      </div>
    </div>
  );
}

function DocumentMarkdown({ content }: Readonly<{ content: string }>) {
  return (
    <div className="text-sm leading-relaxed text-ink-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={MARKDOWN_COMPONENTS}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
