import {
  Box,
  Button,
  Chip,
  Markdown,
  Paragraph,
  Separator,
  separatorVariants,
  Text,
  toneVariants,
} from "@card-kit";
import {
  BookOpen01Icon,
  BrainIcon,
  Delete02Icon,
  Edit02Icon,
  FileEmpty02Icon,
  Folder01Icon,
  Search01Icon,
} from "@icons";
import { formatDistanceToNow } from "date-fns";
import { useState } from "react";
import type { MemoryEntry } from "../api/generated";
import type { MemoryData } from "../chat";
import { CORE_DOCUMENTS } from "./core-documents";
import { surfaceVariants } from "./surface";

interface MemoryCardProps {
  readonly items: MemoryData[];
}

// ─── helpers ────────────────────────────────────────────────────────────────

function outcomeLabel(outcome: "new" | "updated" | "extended" | "duplicate") {
  const map = {
    new: { label: "Saved", color: "success" } as const,
    updated: { label: "Updated", color: "accent" } as const,
    extended: { label: "Extended", color: "accent" } as const,
    duplicate: { label: "Already known", color: "default" } as const,
  };
  return map[outcome];
}

function folderLabel(path: string): string {
  // Show only the last segment for compactness, e.g. "people/family" -> "family"
  const parts = path.split("/").filter(Boolean);
  return parts.at(-1) ?? path;
}

function docTypeName(docType: string): string {
  const found = CORE_DOCUMENTS.find((d) => d.docType === docType);
  return found ? found.fileName : docType;
}

function relativeDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  try {
    return formatDistanceToNow(new Date(iso), { addSuffix: true });
  } catch {
    return null;
  }
}

function memoryRowKey(memory: MemoryEntry): string {
  // Stable React key: prefer the DB id, fall back to a natural composite of
  // the fields that identify a displayed row.
  return `${memory.id ?? memory.category_path}:${memory.version}:${memory.content}`;
}

// ─── sub-components ─────────────────────────────────────────────────────────

function MemoryRow({ memory }: Readonly<{ memory: MemoryEntry }>) {
  const ts = memory.updated_at ?? memory.created_at ?? memory.mentioned_at;
  const rel = relativeDate(ts);
  return (
    <Box
      className={surfaceVariants({
        tone: "inset",
        size: "sm",
        className: "flex flex-col gap-0.5",
      })}
    >
      <Paragraph className="text-sm leading-snug text-ink">
        {memory.content}
      </Paragraph>
      <Box className="flex flex-wrap items-center gap-1.5 pt-1">
        {memory.category_path && (
          <Box className="flex items-center gap-1">
            <Folder01Icon className="size-3 text-ink-ghost" />
            <Text className="text-xs text-ink-faint">
              {folderLabel(memory.category_path)}
            </Text>
          </Box>
        )}
        {rel && <Text className="text-xs text-ink-ghost">{rel}</Text>}
        {memory.version > 1 && (
          <Text className="text-xs text-ink-ghost">v{memory.version}</Text>
        )}
      </Box>
    </Box>
  );
}

// ─── action sections ─────────────────────────────────────────────────────────

function AddSection({
  item,
}: Readonly<{
  item: Extract<MemoryData, { action: "add" }>;
}>) {
  const { label, color } = outcomeLabel(item.outcome);
  return (
    <Box className="flex flex-col gap-2">
      <Box className="flex items-center justify-between gap-2">
        <Box className="flex items-center gap-2">
          <BrainIcon className="size-4 text-ink-muted" />
          <Text className="text-xs font-medium text-ink-body">
            Memory stored
          </Text>
          {item.folder && (
            <Box className="flex items-center gap-1">
              <Folder01Icon className="size-3 text-ink-ghost" />
              <Text className="text-xs text-ink-faint">
                {folderLabel(item.folder)}
              </Text>
            </Box>
          )}
        </Box>
        <Chip size="sm" variant="soft" color={color}>
          <Chip.Label className="text-xs font-medium">{label}</Chip.Label>
        </Chip>
      </Box>
      <Box className="flex flex-col gap-1.5">
        {item.memories.map((m) => (
          <MemoryRow key={memoryRowKey(m)} memory={m} />
        ))}
      </Box>
    </Box>
  );
}

function SearchSection({
  item,
}: Readonly<{
  item: Extract<MemoryData, { action: "search" }>;
}>) {
  return (
    <Box className="flex flex-col gap-2">
      <Box className="flex items-center gap-2">
        <Search01Icon className="size-4 text-ink-muted" />
        <Text className="text-xs font-medium text-ink-body">Memory recall</Text>
        {item.folder && (
          <Box className="flex items-center gap-1">
            <Folder01Icon className="size-3 text-ink-ghost" />
            <Text className="text-xs text-ink-faint">
              {folderLabel(item.folder)}
            </Text>
          </Box>
        )}
        <Chip size="sm" variant="soft" className="ml-auto">
          <Chip.Label
            className={toneVariants({ tone: "muted", className: "text-xs" })}
          >
            {item.memories.length} result{item.memories.length === 1 ? "" : "s"}
          </Chip.Label>
        </Chip>
      </Box>
      {item.memories.length > 0 ? (
        <Box className="flex flex-col gap-1.5">
          {item.memories.map((m) => (
            <MemoryRow key={memoryRowKey(m)} memory={m} />
          ))}
        </Box>
      ) : (
        <Box className={surfaceVariants({ tone: "inset", size: "sm" })}>
          <Paragraph className="text-xs text-ink-faint">
            Nothing found for this query
          </Paragraph>
        </Box>
      )}
    </Box>
  );
}

function UpdateSection({
  item,
}: Readonly<{
  item: Extract<MemoryData, { action: "update" }>;
}>) {
  return (
    <Box className="flex flex-col gap-2">
      <Box className="flex items-center gap-2">
        <Edit02Icon className="size-4 text-ink-muted" />
        <Text className="text-xs font-medium text-ink-body">
          Memory updated
        </Text>
      </Box>
      <Box className="flex flex-col gap-1.5">
        {item.memories.map((m) => (
          <MemoryRow key={memoryRowKey(m)} memory={m} />
        ))}
      </Box>
    </Box>
  );
}

function ForgetSection({
  item,
}: Readonly<{
  item: Extract<MemoryData, { action: "forget" }>;
}>) {
  return (
    <Box className="flex items-center gap-2">
      <Delete02Icon className="size-4 text-ink-faint" />
      <Paragraph className="text-sm text-ink-muted">{item.message}</Paragraph>
    </Box>
  );
}

function JournalSection({
  item,
}: Readonly<{
  item: Extract<MemoryData, { action: "journal" }>;
}>) {
  return (
    <Box className="flex flex-col gap-2">
      <Box className="flex items-center gap-2">
        <BookOpen01Icon className="size-4 text-ink-muted" />
        <Text className="text-xs font-medium text-ink-body">Journal</Text>
        {item.query && (
          <Text className="truncate text-xs text-ink-faint">{item.query}</Text>
        )}
      </Box>
      <Box className="flex flex-col gap-1.5">
        {item.episodes.map((ep) => (
          <Box
            key={ep.date}
            className={surfaceVariants({ tone: "inset", size: "sm" })}
          >
            <Paragraph className="mb-1.5 text-xs font-medium text-ink-muted">
              {ep.date}
            </Paragraph>
            <Box className="flex flex-col gap-1">
              {ep.entries.map((entry) => (
                <Box key={`${entry.time}:${entry.text}`} className="flex gap-2">
                  {entry.time && (
                    <Text className="shrink-0 text-xs text-ink-ghost">
                      {entry.time}
                    </Text>
                  )}
                  <Paragraph className="text-sm leading-snug text-ink">
                    {entry.text}
                  </Paragraph>
                </Box>
              ))}
            </Box>
            {ep.summary && (
              <Paragraph className="mt-2 text-xs leading-relaxed text-ink-faint">
                {ep.summary}
              </Paragraph>
            )}
          </Box>
        ))}
      </Box>
    </Box>
  );
}

function DocumentSection({
  item,
}: Readonly<{
  item: Extract<MemoryData, { action: "document" }>;
}>) {
  const [expanded, setExpanded] = useState(false);
  const { document: doc, updated } = item;
  const displayName = docTypeName(doc.doc_type);
  const preview = doc.content.slice(0, 280);
  const hasMore = doc.content.length > 280;

  return (
    <Box className="flex flex-col gap-2">
      <Box className="flex items-center justify-between gap-2">
        <Box className="flex items-center gap-2">
          <FileEmpty02Icon className="size-4 text-ink-muted" />
          <Text className="text-xs font-medium text-ink-body">
            {displayName}
          </Text>
        </Box>
        {updated && (
          <Chip size="sm" variant="soft" color="accent">
            <Chip.Label className="text-xs font-medium">Updated</Chip.Label>
          </Chip>
        )}
      </Box>
      <Box className={surfaceVariants({ tone: "inset", size: "sm" })}>
        <Markdown
          content={expanded ? doc.content : preview}
          className="text-sm"
          hideCodeToolbar
        />
        {hasMore && (
          <Button
            shape="pill"
            size="sm"
            variant="text"
            onPress={() => setExpanded((v) => !v)}
            tone="faint"
            hoverTone="body"
            className="mt-2 min-w-0 text-xs"
          >
            {expanded ? "Show less" : "Show more"}
          </Button>
        )}
      </Box>
    </Box>
  );
}

// ─── main component ──────────────────────────────────────────────────────────

export function MemoryCard({ items: rawItems }: MemoryCardProps) {
  // The agent may call the same memory tool repeatedly in one turn (e.g.
  // re-reading a document); identical payloads collapse to one section.
  const seen = new Set<string>();
  const items: { item: MemoryData; index: number }[] = [];
  for (const item of rawItems) {
    const serialized = JSON.stringify(item);
    if (!seen.has(serialized)) {
      seen.add(serialized);
      items.push({ item, index: items.length });
    }
  }
  if (items.length === 0) return null;

  return (
    <Box className="flex w-full max-w-md flex-col gap-0 overflow-hidden rounded-2xl bg-card">
      <Box className="flex flex-col gap-3 p-4">
        {items.map(({ item, index }) => (
          <Box key={`${item.action}-${index}`}>
            {index > 0 && (
              <Separator
                className={separatorVariants({
                  surface: "raised",
                  className: "mb-3",
                })}
              />
            )}
            {item.action === "add" && <AddSection item={item} />}
            {item.action === "search" && <SearchSection item={item} />}
            {item.action === "update" && <UpdateSection item={item} />}
            {item.action === "forget" && <ForgetSection item={item} />}
            {item.action === "journal" && <JournalSection item={item} />}
            {item.action === "document" && <DocumentSection item={item} />}
          </Box>
        ))}
      </Box>
    </Box>
  );
}
