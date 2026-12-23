import { cn } from "@/lib/utils";
import { Text } from "./elements";

interface TruncatedTextProps {
  children: string;
  /** Web shows it on hover; a phone opens the row for the rest. */
  fullText?: string;
  lines?: 1 | 2;
  className?: string;
}

export function TruncatedText({
  children,
  lines = 1,
  className,
}: TruncatedTextProps) {
  return (
    <Text className={cn(`line-clamp-${lines}`, className)}>{children}</Text>
  );
}
