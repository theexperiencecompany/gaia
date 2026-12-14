import { TEMPLATES, type Template, toTemplate } from "./templateModel";

/** Words too common to say two tasks are the same thing. */
const FILLER = new Set([
  "the",
  "and",
  "for",
  "with",
  "my",
  "me",
  "every",
  "each",
  "when",
  "what",
  "that",
  "this",
  "from",
  "into",
  "about",
  "your",
  "you",
  "day",
  "week",
  "morning",
  "evening",
  "daily",
  "weekly",
  "tell",
  "remind",
  "send",
  "get",
]);

const wordsOf = (text: string) =>
  new Set(
    text
      .toLowerCase()
      .split(/[^a-z]+/)
      .filter((word) => word.length >= 4 && !FILLER.has(word))
      .map((word) => word.replace(/(ies|es|s)$/, "")),
  );

const CATALOGUE = TEMPLATES.map(toTemplate);

/**
 * The published template a typed task most likely duplicates: it shares at least
 * two real words with the template's name and summary. Prototype matching; the API
 * ranks with embeddings on the same fields.
 */
export function matchTemplate(sentence: string): Template | undefined {
  const typed = wordsOf(sentence);
  if (typed.size < 2) return undefined;
  let best: { template: Template; score: number } | undefined;
  for (const template of CATALOGUE) {
    const theirs = wordsOf(`${template.data.title} ${template.data.summary}`);
    const score = [...typed].filter((word) => theirs.has(word)).length;
    if (score >= 2 && (!best || score > best.score)) best = { template, score };
  }
  return best?.template;
}
