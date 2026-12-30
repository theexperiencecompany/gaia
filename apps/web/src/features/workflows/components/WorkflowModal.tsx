"use client";

import { useEffect, useState } from "react";

import type { WorkflowModalProps } from "@/features/workflows/components/WorkflowModalDialog";
import { clientLazy } from "@/lib/clientLazy";
import { whenIdle } from "@/lib/idle";

const loadDialog = () =>
  import("@/features/workflows/components/WorkflowModalDialog");

const WorkflowModalDialog = clientLazy(loadDialog);

/**
 * The workflow editor. Its form and icon picker (~470 KB) load once the page is idle, or when it
 * first opens, so a screen that only might open it does not wait for them.
 */
export default function WorkflowModal(props: WorkflowModalProps) {
  const [hasOpened, setHasOpened] = useState(props.isOpen);
  if (props.isOpen && !hasOpened) setHasOpened(true);

  useEffect(() => {
    if (process.env.NODE_ENV === "development") return;
    return whenIdle(loadDialog, { timeoutMs: 10_000, fallbackDelayMs: 4_000 });
  }, []);

  return hasOpened ? <WorkflowModalDialog {...props} /> : null;
}
