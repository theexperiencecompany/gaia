import type { MyIntegrationItem } from "@shared/api/generated";

/** Who published an app, beside its name; nothing for one of GAIA's own. */
export function PublisherName({
  creator,
}: Readonly<Pick<MyIntegrationItem, "creator">>) {
  if (!creator?.name) return null;
  return (
    <span className="min-w-0 shrink-[2] truncate text-xs font-normal text-ink-faint">
      by {creator.name}
    </span>
  );
}
