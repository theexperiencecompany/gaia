import { surfaceVariants } from "@shared/cards/surface";
import { EmptyState } from "@/components/shared/EmptyState";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { cn } from "@/lib/utils";

interface LoadErrorProps {
  title: string;
  /** What is still true despite the failed read; left out of the inline form. */
  description?: string;
  onRetry: () => void;
  /** "block" stands in for a whole page or panel; "inline" sits in a row of other content. */
  layout?: "block" | "inline";
  className?: string;
}

/**
 * A read that failed and can be retried. Shown instead of the data, never next
 * to defaults, so nothing on screen passes for what is stored.
 */
export function LoadError({
  title,
  description,
  onRetry,
  layout = "block",
  className,
}: Readonly<LoadErrorProps>) {
  if (layout === "inline") {
    return (
      <div className={cn("flex items-center gap-3", className)}>
        <p className="text-sm text-ink-faint">{title}</p>
        <GaiaButton size="sm" variant="default-soft" onPress={onRetry}>
          Try again
        </GaiaButton>
      </div>
    );
  }
  return (
    <EmptyState
      size="card"
      pose="stuck"
      title={title}
      description={description}
      className={cn(surfaceVariants({ tone: "panel", pad: "none" }), className)}
    >
      <GaiaButton size="sm" variant="default-soft" onPress={onRetry}>
        Try again
      </GaiaButton>
    </EmptyState>
  );
}
