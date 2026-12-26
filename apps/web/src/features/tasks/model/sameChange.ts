import type { Kept } from "@/features/tasks/hooks/useKeptEdits";
import { ownWordsOf } from "@/features/tasks/model/askEdits";
import type { Rewrite } from "@/features/tasks/model/askModel.types";
import type { Changeable } from "@/features/tasks/stores/askEditsStore";

/** Rewrites under way at once: quick for a few, and gentle on the model for sixty. */
const AT_ONCE = 5;

/** Makes the change you asked for in one text in the others too; it goes on while you look at another ask. */
export function sameChangeOf(kept: Kept, onRewrite: Rewrite) {
  const own = ownWordsOf(kept);

  const run = async (said: string, texts: Changeable[]) => {
    const waiting = [...texts];
    const missed: Changeable[] = [];
    let done = 0;
    const tell = () =>
      kept.change(() => ({
        shared: { said, progress: { done, of: texts.length } },
      }));
    tell();
    const work = async () => {
      for (let text = waiting.shift(); text; text = waiting.shift()) {
        try {
          own.set(text.id, await onRewrite(text.now, said, text.to));
        } catch {
          // Told above the list, with a way to try these again.
          missed.push(text);
        }
        done += 1;
        tell();
      }
    };
    await Promise.all(Array.from({ length: AT_ONCE }, work));
    kept.change(() => ({
      shared: { said, missed: missed.length > 0 ? missed : undefined },
    }));
  };

  return { ...kept.edits.shared, run };
}

export type SameChange = ReturnType<typeof sameChangeOf>;
