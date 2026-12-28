"use client";

import { truncateText } from "@shared/utils/formatters";
import { useRef } from "react";
import { useConfirmation } from "@/hooks/useConfirmation";
import { checkUrl } from "@/lib/open-url";

/** Enough of an address to judge it by; the host is always shown whole, above it. */
const MAX_SHOWN_ADDRESS = 300;

/** Ask before opening an address that a stranger's content (an email, an MCP app) names. */
export function useLinkConfirmation() {
  const { confirm, confirmationProps } = useConfirmation();
  const isAsking = useRef(false);

  /** Resolves true once the user agrees to the host; a second question is refused while one is open. */
  const confirmLink = async (url: string): Promise<boolean> => {
    if (isAsking.current) return false;
    // A relative address would open GAIA itself, which no stranger's content may do.
    const safeUrl = checkUrl(URL.canParse(url) ? new URL(url).href : "");
    if (!safeUrl) return false;
    const { host, pathname } = new URL(safeUrl);
    isAsking.current = true;
    try {
      return await confirm({
        title: "Open this link?",
        message: `This opens ${host || pathname}\n\n${truncateText(safeUrl, MAX_SHOWN_ADDRESS)}`,
        confirmText: "Open link",
        defaultAction: "cancel",
      });
    } finally {
      isAsking.current = false;
    }
  };

  return { confirmLink, confirmationProps };
}
