/** A piece of a text, and whether the texts it is held against say it too. */
export interface TextRun {
  text: string;
  isOwn: boolean;
  /** Where it starts in the text. */
  at: number;
}

/** Whether three words in a row stand in the texts something is held against. */
export type IsShared = (run: string) => boolean;

/** Words in a row that count as the same text; fewer would match by chance. */
const RUN = 3;
/** A greeting is a line of its own, and differs in every mail. */
const GREETING_MAX_CHARS = 40;
/** Words before what differs, so it reads as part of its sentence. */
const LEAD_WORDS = 3;

/** Stands before the first word and after the last, so those are held against each other too. */
const EDGE = ["", ""];

/** Every three words in a row; the one at 0 ends on the first word. */
function runsOf(words: string[]): string[] {
  const all = [...EDGE, ...words, ...EDGE];
  return all
    .slice(0, -EDGE.length)
    .map((_, at) => all.slice(at, at + RUN).join(" "));
}

const wordsOf = (text: string) => text.split(/\s+/).filter(Boolean);

/** What more than half of several texts say in the same words. */
export function sharedRuns(texts: string[]): IsShared {
  const seen = new Map<string, number>();
  for (const text of texts)
    for (const run of new Set(runsOf(wordsOf(text))))
      seen.set(run, (seen.get(run) ?? 0) + 1);
  return (run) => (seen.get(run) ?? 0) > texts.length / 2;
}

/** Cuts a text into what the others say too and what only it says. */
export function cutAtOwn(text: string, isShared: IsShared): TextRun[] {
  const words = [...text.matchAll(/\S+/g)];
  const isSame = words.map(() => false);
  runsOf(words.map(([word]) => word)).forEach((run, at) => {
    const from = at - EDGE.length;
    if (isShared(run)) isSame.fill(true, Math.max(from, 0), from + RUN);
  });
  const starts = words.flatMap((word, at) =>
    at === 0 || isSame[at] !== isSame[at - 1]
      ? [{ at: at === 0 ? 0 : word.index, isOwn: !isSame[at] }]
      : [],
  );
  return starts.map(({ at, isOwn }, place) => ({
    at,
    isOwn,
    text: text.slice(at, starts[place + 1]?.at),
  }));
}

/** The sentence that tells one text from the others, from a few words before what differs. */
export function ownPart(text: string, isShared: IsShared): string | undefined {
  const [first = ""] = text.split("\n", 1);
  const skipped =
    first.length < text.length && first.length <= GREETING_MAX_CHARS
      ? first.length
      : 0;
  const own = cutAtOwn(text, isShared).find(
    (run) => run.isOwn && run.at + run.text.trimEnd().length > skipped,
  );
  if (!own) return undefined;
  const from = Math.max(own.at, skipped);
  const before = text
    .slice(skipped, from)
    .split(/(?<=[.?!\n])\s*/)
    .at(-1);
  const lead = wordsOf(before ?? "").slice(-LEAD_WORDS);
  const [rest] = text
    .slice(from)
    .trimStart()
    .split(/(?<=[.?!])\s|\n/, 1);
  return [...lead, rest].join(" ");
}
