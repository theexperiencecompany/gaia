/** The path segment that names the homepage's variant: `/index.md`, the conventional probe for a site's markdown. */
export const HOMEPAGE_MARKDOWN_SEGMENT = "index";

/** Site-relative URL of a page's markdown variant: `/compare/notion` -> `/compare/notion.md`, `/` -> `/index.md`. */
export function markdownPath(pagePath: string): string {
  const trimmed = pagePath.replace(/\/+$/, "");
  return `${trimmed || `/${HOMEPAGE_MARKDOWN_SEGMENT}`}.md`;
}
