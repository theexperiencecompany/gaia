"use client";

import { surfaceVariants } from "@shared/cards/surface";
import dynamic from "next/dynamic";
import type React from "react";
import { type ReactNode, useState } from "react";
import { copyWithFeedback } from "@/lib/clipboard";
import CopyButton from "./CopyButton";
import DownloadButton from "./DownloadButton";

// Dynamic imports keep heavy syntax/diagram deps out of the SSR bundle —
// on Cloudflare Workers via OpenNext every server import lands in
// handler.mjs, so ssr:false here keeps Prism/refractor/mermaid client-only.
const StandardCodeBlock = dynamic(() => import("./StandardCodeBlock"), {
  ssr: false,
  loading: () => (
    <pre
      className={surfaceVariants({
        tone: "inset",
        className: "my-2 overflow-x-auto text-xs text-ink-muted",
      })}
    />
  ),
});

const MermaidTabs = dynamic(() => import("./MermaidTabs"), {
  ssr: false,
  loading: () => (
    <div className="flex h-40 items-center justify-center text-sm text-ink-faint">
      Loading diagram...
    </div>
  ),
});

interface CodeBlockProps extends React.HTMLAttributes<HTMLElement> {
  inline?: boolean;
  className?: string;
  children: ReactNode;
  hideToolbar?: boolean;
  /** A chat turn is still streaming this block; mermaid stays on its code tab until it ends. */
  isStreaming?: boolean;
}

const CodeBlock: React.FC<CodeBlockProps> = ({
  inline,
  className,
  children,
  hideToolbar,
  isStreaming: isLoading = false,
  ...props
}) => {
  // While a turn streams, mermaid starts on its code tab; once it ends the
  // preview is the useful view. Deriving it keeps the tab in sync with the
  // prop without an effect, and a manual pick wins from then on.
  const [pickedTab, setPickedTab] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const activeTab = pickedTab ?? (isLoading ? "code" : "preview");

  const match = /language-(\w+)/.exec(className || "");
  const isMermaid = match && match[1] === "mermaid";

  const handleCopy = async () => {
    if (!(await copyWithFeedback(String(children).replace(/\n$/, "")))) return;
    setCopied(true);
    setTimeout(() => setCopied(false), 4000);
  };

  if (isMermaid) {
    return (
      <div className="relative my-3 flex w-[40vw] max-w-[30vw] flex-col gap-0 overflow-x-visible rounded-t-xl! bg-inset pb-0!">
        <MermaidTabs
          activeTab={activeTab}
          onTabChange={setPickedTab}
          isLoading={isLoading}
          syntaxHighlighterProps={{
            ...props,
            style: props.style,
          }}
        >
          {children}
        </MermaidTabs>
        <div className="absolute top-2 right-1 flex items-center gap-1">
          <DownloadButton
            content={String(children)}
            language={match ? match[1] : undefined}
          />
          <CopyButton copied={copied} onPress={handleCopy} />
        </div>
      </div>
    );
  }

  return (
    <>
      {!inline && match ? (
        <StandardCodeBlock
          className={className}
          copied={copied}
          onCopy={handleCopy}
          hideToolbar={hideToolbar}
        >
          {children}
        </StandardCodeBlock>
      ) : (
        <code
          className={`${className} rounded-md bg-inset px-2 py-1 text-sm text-ink-muted`}
          {...props}
        >
          {children}
        </code>
      )}
    </>
  );
};

export default CodeBlock;
