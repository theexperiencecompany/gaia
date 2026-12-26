import type * as React from "react";

import { cn } from "@/lib/utils";

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        "flex h-9 w-full min-w-0 rounded-lg bg-input px-3 py-1 text-sm text-ink outline-none transition-[color,box-shadow] selection:bg-accent selection:text-accent-foreground placeholder:text-ink-faint hover:bg-card-hover focus-visible:ring-2 focus-visible:ring-line-strong disabled:pointer-events-none disabled:cursor-not-allowed disabled:opacity-50 aria-invalid:ring-2 aria-invalid:ring-danger",
        className,
      )}
      {...props}
    />
  );
}

export { Input };
