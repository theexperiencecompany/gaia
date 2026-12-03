/**
 * Conversation timing pure logic: the gap between changes while no loading row
 * is shown, and which sample a line first appeared in.
 */

export interface ConversationSample {
  /** Milliseconds since the watch started. */
  t: number;
  loading: string | null;
  contentLength: number;
  /** The watched lines the conversation showed at this reading. */
  shown: string[];
}

export function longestBlindWorkMs(samples: ConversationSample[]): number {
  let longest = 0;
  let firstChange: number | null = null;
  for (let i = 1; i < samples.length; i += 1) {
    const [before, now] = [samples[i - 1], samples[i]];
    if (now.loading !== null || before.loading !== null) {
      firstChange = null;
      continue;
    }
    if (now.contentLength === before.contentLength) continue;
    firstChange ??= before.t;
    longest = Math.max(longest, now.t - firstChange);
  }
  return longest;
}

export function firstShownAt(
  samples: ConversationSample[],
  line: string,
): number {
  const first = samples.find((s) => s.shown.includes(line));
  if (!first) throw new Error(`The watch never read "${line}" on screen`);
  return first.t;
}

export function loadingGaps(
  samples: ConversationSample[],
  fromMs: number,
  toMs: number,
): ConversationSample[] {
  return samples.filter(
    (s) => s.t >= fromMs && s.t <= toMs && s.loading === null,
  );
}
