"use client";

import dynamic from "next/dynamic";

// The email card sanitizes with DOMPurify, which needs a browser.
const SeededChat = dynamic(() => import("./SeededChat"), { ssr: false });

export default function ThemePage() {
  return <SeededChat />;
}
