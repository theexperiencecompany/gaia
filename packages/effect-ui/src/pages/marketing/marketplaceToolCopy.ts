// ---------------------------------------------------------------------------
// Tool names and descriptions
// ---------------------------------------------------------------------------

/** `formatToolName` from features/chat/utils/chatUtils.ts. */
export const formatToolName = (toolName: string): string =>
  toolName
    .toLowerCase()
    .replace(/_/g, " ")
    .replace(/-/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase())
    .replace(/\s+tool$/i, "")
    .trim();

const nameToken = (name: string): string =>
  name.toLowerCase().replace(/[^a-z0-9]/g, "");

const escapeRegExp = (value: string): string =>
  value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const FUNCTION_WORDS =
  "a|an|the|and|or|but|for|to|in|on|from|with|by|at|of|as|using|via|within|into|about|when|where|which|that|is|are|was|were|be|been|will|would|can|could|should|must|may|might";
const FUNCTION_WORD = new RegExp(`^(?:${FUNCTION_WORDS})$`, "i");

const indefiniteArticle = (word: string): "a" | "an" => {
  if (/^us/i.test(word)) return "a";
  if (/^eu/i.test(word)) return "a";
  return /^[aeiou]/i.test(word) ? "an" : "a";
};

/** `displayToolName` from marketplace/[slug]/toolCopy.ts. */
export const displayToolName = (
  toolName: string,
  integrationName: string,
): string => {
  const prefix = nameToken(integrationName);
  const words = toolName.split("_").filter(Boolean);
  let consumed = "";
  let end = 0;
  while (end < words.length) {
    const next = consumed + words[end].toLowerCase();
    if (!prefix.startsWith(next)) break;
    consumed = next;
    end += 1;
    if (consumed === prefix) break;
  }
  if (consumed !== prefix || end === words.length) {
    return formatToolName(toolName);
  }
  return formatToolName(words.slice(end).join("_"));
};

/** `displayToolDescription` from marketplace/[slug]/toolCopy.ts. */
export const displayToolDescription = (
  description: string,
  integrationName: string,
): string => {
  if (description === "") return description;
  const name = escapeRegExp(integrationName);
  const startsWithName = new RegExp(`^\\s*${name}\\b`, "i").test(description);

  const cleaned = description
    .replace(new RegExp(`\\bthe\\s+${name}\\s+API\\b`, "gi"), "the API")
    .replace(new RegExp(`\\b${name}\\s+API\\b`, "gi"), "the API")
    .replace(new RegExp(`\\b${name}'s\\b`, "gi"), "its")
    .replace(
      new RegExp(
        `\\b(in|on|from|to|with|by|at|of|via|within|into)\\s+${name}\\s+(?=(?:${FUNCTION_WORDS})\\b)`,
        "gi",
      ),
      "",
    )
    .replace(
      new RegExp(
        `\\b(a|an)\\s+${name}\\s+(?!(?:Actions|Pages|Codespaces?|Enterprise|Business|Connect|RTM)\\b)([A-Za-z]+)`,
        "gi",
      ),
      (_match, _article: string, next: string) =>
        `${indefiniteArticle(next)} ${next}`,
    )
    .replace(
      new RegExp(`\\b${name}\\b\\s+`, "gi"),
      (match, offset: number, full: string) => {
        const nextWord = full
          .slice(offset + match.length)
          .match(/^[A-Za-z]+/)?.[0];
        return nextWord &&
          /^[a-z]/.test(nextWord) &&
          !FUNCTION_WORD.test(nextWord)
          ? ""
          : match;
      },
    )
    .replace(/\s+/g, " ")
    .replace(/\s+([,.;:!?])/g, "$1")
    .trim();

  if (!startsWithName || cleaned === "") return cleaned;
  return cleaned.charAt(0).toUpperCase() + cleaned.slice(1);
};
