"use client";

import dynamic from "next/dynamic";

// The chat's stores read the browser as they load.
const MadeUpChat = dynamic(() => import("./MadeUpChat"), { ssr: false });

/** The chat on made-up messages, one state at a time: `/dev/chat?state=turn`. */
export default function ChatPreviewPage() {
  return <MadeUpChat />;
}
