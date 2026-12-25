import type { ReactNode } from "react";
import { cn } from "@/lib/utils";

interface HomeHeadingProps {
  title: ReactNode;
  children?: ReactNode;
  /** Beside what it introduces, instead of centred over it. */
  isBeside?: boolean;
}

/** The one heading every homepage section uses: a title and a sentence. */
export function HomeHeading({
  title,
  children,
  isBeside = false,
}: Readonly<HomeHeadingProps>) {
  return (
    <div className={cn(!isBeside && "mx-auto max-w-5xl px-5 text-center")}>
      <h2 className="[text-box:trim-start_cap_alphabetic] text-balance font-serif text-4xl leading-[1.08] font-semibold tracking-[-0.02em] text-ink-strong sm:text-5xl">
        {title}
      </h2>
      {children && (
        <p
          className={cn(
            "mt-4 max-w-2xl text-balance text-lg leading-relaxed text-ink-muted",
            !isBeside && "mx-auto",
          )}
        >
          {children}
        </p>
      )}
    </div>
  );
}
