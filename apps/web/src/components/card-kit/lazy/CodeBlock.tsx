"use client";

import { clientLazy } from "@/lib/clientLazy";

const LazyChatCodeBlock = clientLazy(() =>
  import("@/features/chat/components/code-block/ChatCodeBlock").then((m) => ({
    default: m.ChatCodeBlock,
  })),
);

/** Highlighted code with its own copy button. */
export const CodeBlock = ({
  code,
  language,
}: {
  code: string;
  language: string;
}) => (
  <LazyChatCodeBlock className={`language-${language}`}>
    {code}
  </LazyChatCodeBlock>
);
