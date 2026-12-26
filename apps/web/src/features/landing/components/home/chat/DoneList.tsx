import { CheckmarkCircle02Icon } from "@icons";
import Image from "next/image";
import type { Did } from "@/features/landing/components/home/chat/stories";
import type { StoryProgress } from "@/features/landing/components/home/chat/useStories";
import { cn } from "@/lib/utils";

/** Between one thing getting done and the next. */
const NEXT_MS = 380;

interface JobProps {
  did: Did;
  /** Its place among the things done in the same go. */
  turn: number;
  isDone: boolean;
}

function Job({ did, turn, isDone }: Readonly<JobProps>) {
  const transitionDelay = `${isDone ? turn * NEXT_MS : 0}ms`;
  return (
    <li className="flex items-center gap-4">
      <span className="relative shrink-0">
        <Image
          src={did.icon}
          alt=""
          width={80}
          height={80}
          className={cn(
            "size-10 object-contain transition-[opacity,filter] duration-400",
            !isDone && "opacity-30 grayscale",
          )}
          style={{ transitionDelay }}
        />
        <CheckmarkCircle02Icon
          className={cn(
            "absolute -right-1 -bottom-1 size-5 rounded-full bg-page text-success transition-[scale,opacity] duration-300 ease-out",
            isDone ? "scale-100 opacity-100" : "scale-50 opacity-0",
          )}
          style={{ transitionDelay }}
        />
      </span>
      <span
        className={cn(
          "text-lg leading-snug transition-colors duration-400",
          isDone ? "text-ink" : "text-ink-ghost",
        )}
        style={{ transitionDelay }}
      >
        {did.what}
      </span>
    </li>
  );
}

/** Everything GAIA does for a few texts, ticked off as it happens. */
export function DoneList({ progress }: Readonly<{ progress: StoryProgress }>) {
  const { story, run, has } = progress;
  const texts = story.ask === null ? "one text" : "two texts";
  return (
    <div
      key={run}
      className="animate-in transition-none duration-300 fade-in motion-reduce:animate-none"
    >
      <ul className="space-y-4">
        {story.before.map((did, turn) => (
          <Job key={did.what} did={did} turn={turn} isDone={has("working")} />
        ))}
        {story.afterYes.map((did, turn) => (
          <Job key={did.what} did={did} turn={turn} isDone={has("doing")} />
        ))}
      </ul>
      <p
        className={cn(
          "mt-7 text-ink-muted transition-opacity duration-500",
          has("done") ? "opacity-100 delay-500" : "opacity-0",
        )}
      >
        {story.before.length + story.afterYes.length} things done, for {texts}{" "}
        from you.
      </p>
    </div>
  );
}
