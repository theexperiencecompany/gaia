"use client";

import { getFaviconUrl } from "@shared/cards/favicon";
import Image from "next/image";
import type React from "react";
import { useEffect } from "react";
import ReactMarkdown from "react-markdown";
import rehypeKatex from "rehype-katex";
import remarkBreaks from "remark-breaks";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import remarkSmartypants from "remark-smartypants";
import remarkSupersub from "remark-supersub";
import CodeBlock from "@/features/chat/components/code-block/CodeBlock";
import CustomAnchor from "@/features/chat/components/code-block/CustomAnchor";
import { getImageDimensions } from "@/lib/imageDimensions";
import { cn } from "@/lib/utils";
import { useImageDialog } from "@/stores/uiStore";

import { slugifyHeading } from "../utils/parseHeadings";
import { rehypeSplitMarkdownSections } from "../utils/splitMarkdownSections";

function extractText(node: React.ReactNode): string {
  if (typeof node === "string") return node;
  if (typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(extractText).join("");
  if (node !== null && typeof node === "object" && "props" in node) {
    return extractText(
      (node as { props: { children?: React.ReactNode } }).props.children,
    );
  }
  return "";
}

function headingId(children: React.ReactNode): string {
  return slugifyHeading(extractText(children));
}

export default function MarkdownWrapper({
  content,
}: Readonly<{ content: string }>) {
  const { openDialog } = useImageDialog();

  useEffect(() => {
    if (/\$[^$]+\$|\\\(|\\\[|\\begin\{/.test(content)) {
      void import("katex/dist/katex.min.css");
    }
  }, [content]);

  return (
    <div
      className={cn(
        "max-w-none text-lg leading-relaxed font-light text-ink-body",
      )}
    >
      <ReactMarkdown
        components={{
          code: ({ className, children, ...props }) => (
            <CodeBlock className={className} {...props}>
              {children}
            </CodeBlock>
          ),
          h1: ({ children, ...props }) => (
            <h1
              id={headingId(children)}
              className="mt-14 mb-5 text-5xl font-semibold tracking-tight text-ink scroll-mt-28"
              {...props}
            >
              {children}
            </h1>
          ),
          h2: ({ children, ...props }) => (
            <h2
              id={headingId(children)}
              className="mt-12 mb-4 text-4xl font-semibold tracking-tight text-ink scroll-mt-28"
              {...props}
            >
              {children}
            </h2>
          ),
          h3: ({ children, ...props }) => (
            <h3
              id={headingId(children)}
              className="mt-10 mb-3 text-3xl font-semibold tracking-tight text-ink scroll-mt-28"
              {...props}
            >
              {children}
            </h3>
          ),
          ul: ({ ...props }) => (
            <ul className="my-6 list-disc space-y-2 pl-6" {...props} />
          ),
          ol: ({ ...props }) => (
            <ol className="my-6 list-decimal space-y-2 pl-6" {...props} />
          ),
          a: ({ href, children }) => (
            <CustomAnchor
              href={href}
              favicon={getFaviconUrl(href ?? "") ?? undefined}
            >
              {children}
            </CustomAnchor>
          ),
          blockquote: ({ ...props }) => (
            <blockquote
              className="my-6 border-l-2 border-t-0 border-ink-muted bg-panel py-4 pl-5 not-italic"
              {...props}
            />
          ),
          hr: ({ ...props }) => (
            <hr className="my-12 border-t border-line" {...props} />
          ),
          p: ({ ...props }) => (
            <p
              className="my-5 leading-relaxed first:mt-0 last:mb-0"
              {...props}
            />
          ),
          li: ({ ...props }) => <li className="leading-relaxed" {...props} />,
          img: ({ alt, src, title }) => {
            const imageSrc = src as string;
            const { width, height } = getImageDimensions(imageSrc);

            return (
              <Image
                width={width}
                height={height}
                alt={alt ?? ""}
                title={title}
                className="mx-auto my-8 h-auto w-full cursor-pointer rounded-xl transition hover:opacity-80"
                src={imageSrc}
                onClick={() => openDialog(imageSrc)}
              />
            );
          },
          pre: ({ ...props }) => (
            <pre className="my-8 font-serif! text-wrap" {...props} />
          ),
          table: ({ ...props }) => (
            <div className="my-8 overflow-x-auto">
              <table
                className="min-w-full border-collapse border-line-strong"
                {...props}
              />
            </div>
          ),
          thead: ({ ...props }) => (
            <thead
              className="border border-line-strong bg-control"
              {...props}
            />
          ),
          tbody: ({ ...props }) => <tbody {...props} />,
          tr: ({ ...props }) => (
            <tr className="border-b border-line-strong" {...props} />
          ),
          th: ({ ...props }) => (
            <th
              className="border border-line-strong px-4 py-2 text-left font-bold"
              {...props}
            />
          ),
          td: ({ ...props }) => (
            <td className="border border-line-strong px-4 py-2" {...props} />
          ),
        }}
        remarkPlugins={[
          remarkGfm,
          remarkBreaks,
          remarkMath,
          remarkSmartypants,
          remarkSupersub,
        ]}
        rehypePlugins={[rehypeKatex, rehypeSplitMarkdownSections]}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
