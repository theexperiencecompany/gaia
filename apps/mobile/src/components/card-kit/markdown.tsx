import { useResolveClassNames } from "uniwind";
import { MarkdownRenderer } from "@/components/ui/markdown-renderer";
import { cn } from "@/lib/utils";
import { useInheritedTextStyle } from "./text-style";

interface MarkdownProps {
  content: string;
  className?: string;
  /** Web's copy bar over a code block; the phone's block has none to hide. */
  hideCodeToolbar?: boolean;
}

export function Markdown({ content, className }: MarkdownProps) {
  const style = useResolveClassNames(
    cn("text-base text-zinc-100", useInheritedTextStyle(), className),
  );
  return (
    <MarkdownRenderer
      content={content}
      color={style.color as string}
      fontSize={style.fontSize}
    />
  );
}
