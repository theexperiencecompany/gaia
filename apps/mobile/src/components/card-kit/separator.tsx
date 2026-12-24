import { tv } from "tailwind-variants";
import { cn } from "@/lib/utils";
import { Box } from "./elements";

export function Separator({ className }: { className?: string }) {
  return <Box className={cn("h-px w-full bg-zinc-700/60", className)} />;
}

/** Web's raised separator, a zinc-700 line on a zinc-800 card, is this one's only look. */
export const separatorVariants = tv({
  variants: { surface: { default: "", raised: "bg-zinc-700" } },
});
