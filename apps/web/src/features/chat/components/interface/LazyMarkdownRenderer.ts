import dynamic from "next/dynamic";

/** MarkdownRenderer for screens that only might show markdown (a notification, a briefing); still rendered on the server. */
export const LazyMarkdownRenderer = dynamic(
  () => import("@/features/chat/components/interface/MarkdownRenderer"),
);
