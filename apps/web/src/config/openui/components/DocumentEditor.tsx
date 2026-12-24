"use client";

import {
  Dropdown,
  DropdownItem,
  DropdownMenu,
  DropdownTrigger,
} from "@heroui/react";
import { Copy01Icon, Tick01Icon } from "@icons";
import { EditorContent, useEditor } from "@tiptap/react";
import { BubbleMenu } from "@tiptap/react/menus";
import StarterKit from "@tiptap/starter-kit";
import React from "react";
import type { z } from "zod";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { ChevronDown } from "@/components/shared/icons";
import { copyWithFeedback } from "@/lib/clipboard";
import { ToolCard } from "../primitives/ToolCard";
import type { textDocumentSchema } from "../promptSpecs";

// ---------------------------------------------------------------------------
// HTML → Markdown converter (handles tiptap output)
// ---------------------------------------------------------------------------

function htmlToMarkdown(html: string): string {
  if (typeof window === "undefined") return html;
  const doc = new DOMParser().parseFromString(html, "text/html");

  function nodeToMd(node: Node): string {
    if (node.nodeType === Node.TEXT_NODE) return node.textContent ?? "";
    if (node.nodeType !== Node.ELEMENT_NODE) return "";
    const el = node as Element;
    const tag = el.tagName.toLowerCase();
    const inner = Array.from(el.childNodes).map(nodeToMd).join("");

    switch (tag) {
      case "h1":
        return `# ${inner}\n\n`;
      case "h2":
        return `## ${inner}\n\n`;
      case "h3":
        return `### ${inner}\n\n`;
      case "p":
        return `${inner}\n\n`;
      case "strong":
      case "b":
        return `**${inner}**`;
      case "em":
      case "i":
        return `*${inner}*`;
      case "u":
        return `__${inner}__`;
      case "br":
        return "\n";
      case "ul":
        return `${inner}\n`;
      case "ol": {
        let index = 0;
        return `${Array.from(el.children)
          .map((child) => {
            if (child.tagName.toLowerCase() === "li") {
              index += 1;
              return `${index}. ${Array.from(child.childNodes).map(nodeToMd).join("")}\n`;
            }
            return nodeToMd(child);
          })
          .join("")}\n`;
      }
      case "li":
        return `- ${inner}\n`;
      case "body":
        return inner;
      default:
        return inner;
    }
  }

  return nodeToMd(doc.body)
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

// ---------------------------------------------------------------------------
// Toolbar button (used inside BubbleMenu)
// ---------------------------------------------------------------------------

interface ToolbarButtonProps {
  active?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}

function ToolbarButton({
  active,
  onClick,
  children,
}: Readonly<ToolbarButtonProps>) {
  return (
    <GaiaButton
      variant="ghost"
      size="sm"
      onPress={() => onClick()}
      className={[
        "h-7 min-w-7 rounded px-1.5",
        "text-xs font-semibold transition-all duration-100",
        active
          ? "bg-zinc-600 text-zinc-100"
          : "text-zinc-400 hover:bg-zinc-500 hover:text-zinc-50",
      ].join(" ")}
    >
      {children}
    </GaiaButton>
  );
}

// ---------------------------------------------------------------------------
// View
// ---------------------------------------------------------------------------

export function TextDocumentView(props: z.infer<typeof textDocumentSchema>) {
  const { title, fields, body } = props;
  const [copied, setCopied] = React.useState(false);

  const editor = useEditor({
    extensions: [
      StarterKit.configure({
        link: {
          autolink: true,
          openOnClick: true,
          HTMLAttributes: { target: "_blank", rel: "noopener noreferrer" },
        },
        trailingNode: false,
      }),
    ],
    content: body,
    // Defer first render to the client to avoid SSR hydration mismatches.
    immediatelyRender: false,
    // The bubble menu reads isActive() on render, so re-render per transaction.
    shouldRerenderOnTransaction: true,
    editorProps: {
      attributes: {
        class:
          "outline-none text-sm text-zinc-200 leading-relaxed min-h-[120px]",
      },
    },
  });

  // Re-apply streamed body: tiptap only reads `content` at creation.
  const lastBodyRef = React.useRef(body);
  React.useEffect(() => {
    if (!editor || body === lastBodyRef.current) return;
    lastBodyRef.current = body;
    editor.commands.setContent(body, { emitUpdate: false });
  }, [editor, body]);

  const flashCopied = (copied: boolean) => {
    if (!copied) return;
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const copyAsMarkdown = React.useCallback(() => {
    const fieldLines = (fields ?? [])
      .map((f) => `**${f.label}:** ${f.value}`)
      .join("\n");
    const bodyMd = htmlToMarkdown(editor?.getHTML() ?? "");
    const full = [fieldLines, bodyMd].filter(Boolean).join("\n\n");
    void copyWithFeedback(full).then(flashCopied);
  }, [fields, editor]);

  const copyAsText = React.useCallback(() => {
    const fieldLines = (fields ?? [])
      .map((f) => `${f.label}: ${f.value}`)
      .join("\n");
    const bodyText = editor?.getText() ?? "";
    const full = [fieldLines, bodyText].filter(Boolean).join("\n\n");
    void copyWithFeedback(full).then(flashCopied);
  }, [fields, editor]);

  return (
    <ToolCard size="wide" className="openui-document">
      {/* Header */}
      <div className="flex items-center justify-between">
        <span className="text-sm font-semibold text-zinc-100">{title}</span>

        {/* Copy button group */}
        <div
          className={[
            "flex items-center rounded-lg overflow-hidden transition-all duration-150",
            copied ? "bg-emerald-500/20" : "bg-white/[0.06]",
          ].join(" ")}
        >
          {/* Main copy button — copies as markdown */}
          <GaiaButton
            isIconOnly
            variant="ghost"
            size="sm"
            tone={copied ? "default" : "muted"}
            onPress={copyAsMarkdown}
            aria-label={copied ? "Copied" : "Copy as Markdown"}
          >
            {copied ? (
              <Tick01Icon size={14} className="text-emerald-400" />
            ) : (
              <Copy01Icon size={14} />
            )}
          </GaiaButton>

          {/* Divider */}
          <div
            className={[
              "h-4 w-px",
              copied ? "bg-emerald-500/30" : "bg-zinc-600",
            ].join(" ")}
          />

          {/* Chevron dropdown trigger */}
          <Dropdown>
            <DropdownTrigger>
              <GaiaButton
                isIconOnly
                variant="ghost"
                size="sm"
                tone={copied ? "default" : "muted"}
                aria-label="Copy options"
              >
                <ChevronDown
                  width={12}
                  height={12}
                  className={copied ? "text-emerald-400" : undefined}
                />
              </GaiaButton>
            </DropdownTrigger>
            <Dropdown.Popover placement="bottom end">
              <DropdownMenu
                aria-label="Copy options"
                onAction={(key) => {
                  if (key === "markdown") copyAsMarkdown();
                  if (key === "text") copyAsText();
                }}
              >
                <DropdownItem
                  id="markdown"
                  key="markdown"
                  textValue="Copy as Markdown"
                >
                  Copy as Markdown
                </DropdownItem>
                <DropdownItem
                  id="text"
                  key="text"
                  textValue="Copy as Plain Text"
                >
                  Copy as Plain Text
                </DropdownItem>
              </DropdownMenu>
            </Dropdown.Popover>
          </Dropdown>
        </div>
      </div>

      {/* Fields */}
      {fields && fields.length > 0 && (
        <div className="space-y-1">
          {fields.map((field) => (
            <div key={JSON.stringify(field)} className="flex gap-2 text-sm">
              <span className="min-w-16 shrink-0 font-medium text-zinc-400">
                {field.label}
              </span>
              <span className="text-zinc-200">{field.value}</span>
            </div>
          ))}
        </div>
      )}

      {/* Divider */}
      <div className="h-px bg-zinc-700" />

      {/* Bubble menu — appears on text selection */}
      {editor && (
        <BubbleMenu
          editor={editor}
          className="flex items-center gap-0.5 rounded-2xl bg-zinc-700 p-1 shadow-lg"
        >
          <ToolbarButton
            active={editor.isActive("heading", { level: 1 })}
            onClick={() =>
              editor.chain().focus().toggleHeading({ level: 1 }).run()
            }
          >
            H1
          </ToolbarButton>
          <ToolbarButton
            active={editor.isActive("heading", { level: 2 })}
            onClick={() =>
              editor.chain().focus().toggleHeading({ level: 2 }).run()
            }
          >
            H2
          </ToolbarButton>
          <ToolbarButton
            active={editor.isActive("paragraph")}
            onClick={() => editor.chain().focus().setParagraph().run()}
          >
            P
          </ToolbarButton>
          <div className="mx-1 h-4 w-px bg-zinc-600" />
          <ToolbarButton
            active={editor.isActive("bold")}
            onClick={() => editor.chain().focus().toggleBold().run()}
          >
            <span className="font-bold">B</span>
          </ToolbarButton>
          <ToolbarButton
            active={editor.isActive("italic")}
            onClick={() => editor.chain().focus().toggleItalic().run()}
          >
            <span className="italic">I</span>
          </ToolbarButton>
          <ToolbarButton
            active={editor.isActive("underline")}
            onClick={() => editor.chain().focus().toggleUnderline().run()}
          >
            <span className="underline">U</span>
          </ToolbarButton>
        </BubbleMenu>
      )}

      {/* Editor */}
      <div
        className={[
          "[&_.ProseMirror>*:first-child]:mt-0",
          "[&_.ProseMirror_h1]:mt-5 [&_.ProseMirror_h1]:mb-2 [&_.ProseMirror_h1]:text-lg [&_.ProseMirror_h1]:font-semibold [&_.ProseMirror_h1]:leading-snug [&_.ProseMirror_h1]:text-zinc-100",
          "[&_.ProseMirror_h2]:mt-4 [&_.ProseMirror_h2]:mb-1.5 [&_.ProseMirror_h2]:text-base [&_.ProseMirror_h2]:font-semibold [&_.ProseMirror_h2]:leading-snug [&_.ProseMirror_h2]:text-zinc-100",
          "[&_.ProseMirror_h3]:mt-3 [&_.ProseMirror_h3]:mb-1 [&_.ProseMirror_h3]:text-sm [&_.ProseMirror_h3]:font-semibold [&_.ProseMirror_h3]:text-zinc-200",
          "[&_.ProseMirror_h4]:mt-3 [&_.ProseMirror_h4]:mb-1 [&_.ProseMirror_h4]:text-sm [&_.ProseMirror_h4]:font-semibold [&_.ProseMirror_h4]:text-zinc-300",
          "[&_.ProseMirror_:is(h5,h6)]:mt-3 [&_.ProseMirror_:is(h5,h6)]:mb-1 [&_.ProseMirror_:is(h5,h6)]:text-xs [&_.ProseMirror_:is(h5,h6)]:font-semibold [&_.ProseMirror_:is(h5,h6)]:uppercase [&_.ProseMirror_:is(h5,h6)]:tracking-wide [&_.ProseMirror_:is(h5,h6)]:text-zinc-400",
          "[&_.ProseMirror_p]:text-sm [&_.ProseMirror_p]:leading-relaxed [&_.ProseMirror_p]:text-zinc-300 [&_.ProseMirror_p+p]:mt-2.5",
          "[&_.ProseMirror_strong]:font-semibold [&_.ProseMirror_strong]:text-zinc-100",
          "[&_.ProseMirror_em]:italic [&_.ProseMirror_s]:line-through [&_.ProseMirror_s]:text-zinc-400",
          "[&_.ProseMirror_a]:font-medium [&_.ProseMirror_a]:text-accent [&_.ProseMirror_a]:underline [&_.ProseMirror_a]:decoration-accent/40 [&_.ProseMirror_a]:underline-offset-2 [&_.ProseMirror_a]:transition-colors hover:[&_.ProseMirror_a]:decoration-accent",
          "[&_.ProseMirror_ul]:my-2 [&_.ProseMirror_ul]:list-disc [&_.ProseMirror_ul]:pl-5",
          "[&_.ProseMirror_ol]:my-2 [&_.ProseMirror_ol]:list-decimal [&_.ProseMirror_ol]:pl-5",
          "[&_.ProseMirror_li]:my-0.5 [&_.ProseMirror_li]:text-sm [&_.ProseMirror_li]:leading-relaxed [&_.ProseMirror_li]:text-zinc-300 [&_.ProseMirror_li]:marker:text-zinc-500",
          "[&_.ProseMirror_li>ul]:my-1 [&_.ProseMirror_li>ol]:my-1",
          "[&_.ProseMirror_blockquote]:my-2 [&_.ProseMirror_blockquote]:border-l-2 [&_.ProseMirror_blockquote]:border-zinc-600 [&_.ProseMirror_blockquote]:pl-3 [&_.ProseMirror_blockquote]:text-zinc-400 [&_.ProseMirror_blockquote]:italic",
          "[&_.ProseMirror_code]:rounded [&_.ProseMirror_code]:bg-zinc-800 [&_.ProseMirror_code]:px-1 [&_.ProseMirror_code]:py-0.5 [&_.ProseMirror_code]:font-mono [&_.ProseMirror_code]:text-[0.8125rem] [&_.ProseMirror_code]:text-zinc-200",
          "[&_.ProseMirror_pre]:my-2 [&_.ProseMirror_pre]:overflow-x-auto [&_.ProseMirror_pre]:rounded-xl [&_.ProseMirror_pre]:bg-zinc-950 [&_.ProseMirror_pre]:p-3 [&_.ProseMirror_pre]:text-[0.8125rem] [&_.ProseMirror_pre]:leading-relaxed [&_.ProseMirror_pre_code]:bg-transparent [&_.ProseMirror_pre_code]:p-0",
          "[&_.ProseMirror_hr]:my-4 [&_.ProseMirror_hr]:border-zinc-700",
        ].join(" ")}
      >
        <EditorContent editor={editor} />
      </div>
    </ToolCard>
  );
}
