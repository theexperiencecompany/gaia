import type { MyIntegrationItem } from "@shared/api/generated";

const NO_LONGER_PUBLISHED = "No longer published by its creator";

/** One quiet line on a connector its publisher withdrew: the user keeps the copy they approved. */
export function NoLongerPublishedNote({
  integration,
  className = "",
}: {
  integration: MyIntegrationItem;
  className?: string;
}) {
  if (!integration.noLongerPublished) return null;
  return (
    <span className={`text-xs text-ink-faint ${className}`}>
      {NO_LONGER_PUBLISHED}
    </span>
  );
}
