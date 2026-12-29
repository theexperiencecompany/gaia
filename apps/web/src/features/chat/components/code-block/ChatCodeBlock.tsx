"use client";

import { type ComponentProps, memo } from "react";
import CodeBlock from "./CodeBlock";

/**
 * CodeBlock inside a chat message. Receives `isStreaming` directly from
 * MarkdownRenderer instead of subscribing every historical code block to the
 * global live-loading store (which re-rendered all code blocks on every token).
 */
export const ChatCodeBlock = memo(function ChatCodeBlock({
  isStreaming = false,
  ...props
}: Omit<ComponentProps<typeof CodeBlock>, "isStreaming"> & {
  isStreaming?: boolean;
}) {
  return <CodeBlock {...props} isStreaming={isStreaming} />;
});
