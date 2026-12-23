import type { TaskTemplateResponse } from "@shared/api/generated";

/** Words too common to say two tasks are the same thing. */
const FILLER = new Set(
  "the and for with every each when what that this from into about your week morning evening daily weekly tell remind send".split(
    " ",
  ),
);

/** Shorter words say too little to match on. */
const MIN_WORD = 4;
/** Real words a typed task has to share with a template to be called the same. */
const MIN_SHARED = 2;

const wordsOf = (text: string) =>
  new Set(
    text
      .toLowerCase()
      .split(/[^a-z]+/)
      .filter((word) => word.length >= MIN_WORD && !FILLER.has(word))
      .map((word) => word.replace(/(ies|es|s)$/, "")),
  );

/** The published template a typed task most likely repeats, by the words of its name and summary. */
export function matchTemplate(
  sentence: string,
  templates: TaskTemplateResponse[],
): TaskTemplateResponse | undefined {
  const typed = wordsOf(sentence);
  if (typed.size < MIN_SHARED) return undefined;
  let best: { template: TaskTemplateResponse; score: number } | undefined;
  for (const template of templates) {
    const theirs = wordsOf(`${template.title} ${template.summary}`);
    const score = [...typed].filter((word) => theirs.has(word)).length;
    if (score >= MIN_SHARED && (!best || score > best.score))
      best = { template, score };
  }
  return best?.template;
}
