"use client";

import { useEffect, useRef, useState } from "react";

import { cn } from "@/lib/utils";

import type { Heading } from "../utils/parseHeadings";

interface TableOfContentsProps {
  headings: Heading[];
}

export default function TableOfContents({
  headings,
}: Readonly<TableOfContentsProps>) {
  const [activeId, setActiveId] = useState<string>("");

  const headingsRef = useRef(headings);
  useEffect(() => {
    headingsRef.current = headings;
  });

  useEffect(() => {
    const onScroll = () => {
      const scrollY = window.scrollY + 140;

      let currentId = "";
      for (const { id } of headingsRef.current) {
        const el = document.getElementById(id);
        if (el && el.offsetTop <= scrollY) {
          currentId = id;
        }
      }
      setActiveId(currentId);
    };

    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
    return () => window.removeEventListener("scroll", onScroll);
  }, []);

  if (headings.length === 0) return null;

  return (
    <nav
      aria-label="Table of contents"
      className="sticky top-28 w-full max-w-56"
    >
      <p className="mb-3 text-sm font-medium text-ink-faint">On this page</p>
      <ul className="space-y-0.5">
        {headings.map((heading) => {
          const isActive = activeId === heading.id;
          return (
            <li key={heading.id}>
              <a
                href={`#${heading.id}`}
                onClick={(e) => {
                  e.preventDefault();
                  const el = document.getElementById(heading.id);
                  if (el) {
                    const top =
                      el.getBoundingClientRect().top + window.scrollY - 100;
                    window.scrollTo({ top, behavior: "smooth" });
                  }
                }}
                className={cn(
                  "block border-l py-1 text-sm leading-snug transition-colors duration-150",
                  heading.level === 1
                    ? "pl-3"
                    : heading.level === 2
                      ? "pl-3"
                      : "pl-6",
                  isActive
                    ? "border-l-ink-faint text-ink"
                    : "border-l-transparent text-ink-faint hover:border-l-line-strong hover:text-ink-body",
                )}
              >
                {heading.text}
              </a>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
