/**
 * Renders a {@link Card} as one CommonMark string.
 *
 * This is the card on every platform without a native card format (WhatsApp,
 * iMessage), and the exact text reported to the API as what the user was shown.
 * A link button becomes its bare URL, never a label (the platform links it).
 * Other buttons cannot be tapped in text, so they are left out and the card's
 * `textHint` says what to reply instead.
 *
 * @module
 */
import { linkActions } from "./invoke";
import type {
  Card,
  CardBlock,
  CardCodeBlock,
  CardListBlock,
  CardQuoteBlock,
} from "./types";

/** A quote as CommonMark: every line behind `>`, the cite on its own line. */
export function quoteMarkdown(block: CardQuoteBlock): string {
  const lines = block.markdown.split("\n").map((line) => `> ${line}`);
  if (block.cite) lines.push(`> _${block.cite}_`);
  return lines.join("\n");
}

/** A title from the outside world, unable to close its own `[title](url)` or open another. */
function plainTitle(title: string): string {
  return title.replaceAll("[", "(").replaceAll("]", ")");
}

/** A list as CommonMark: the title (linked when it has a URL), then its meta and snippet. */
export function listMarkdown(block: CardListBlock): string {
  const lines = block.items.map((item) => {
    const name = plainTitle(item.title);
    const title = item.url ? `[${name}](${item.url})` : `**${name}**`;
    const meta = item.meta ? `\n_${item.meta}_` : "";
    const body = item.body ? `\n${item.body}` : "";
    return `- ${title}${meta}${body}`;
  });
  if (block.hiddenCount > 0) lines.push(`_and ${block.hiddenCount} more_`);
  return lines.join("\n\n");
}

/**
 * Code as a fenced CommonMark block. A fence inside the code gets zero-width spaces: a longer
 * outer fence is the CommonMark answer, but WhatsApp, Telegram and Discord know only three.
 */
export function codeMarkdown(block: CardCodeBlock): string {
  const code = block.code.replaceAll(/`{3,}/g, (run) =>
    [...run].join("\u200B"),
  );
  return `\`\`\`${block.language ?? ""}\n${code}\n\`\`\``;
}

function renderBlock(block: CardBlock): string[] {
  if (block.kind === "text") return [block.markdown];
  if (block.kind === "quote") return [quoteMarkdown(block)];
  if (block.kind === "list") return [listMarkdown(block)];
  if (block.kind === "code") return [codeMarkdown(block)];
  if (block.kind === "image") return [`[${block.alt}](${block.url})`];
  return block.fields.map((field) => `**${field.label}**\n${field.value}`);
}

export function renderCardText(card: Card): string {
  const parts: string[] = [];
  if (card.author) parts.push(card.author.name);
  if (card.title) parts.push(`**${card.title}**`);
  parts.push(...card.blocks.flatMap(renderBlock));
  // No buttons here: the bare URLs, which every chat app links (and iMessage previews).
  const links = linkActions(card);
  if (links.length > 0) {
    parts.push(links.map((link) => link.url).join("\n"));
  }
  if (card.textHint) parts.push(card.textHint);
  if (card.footer) parts.push(`_${card.footer}_`);
  return parts.join("\n\n");
}
