import { useCallback } from "react";
import { sanitizeEmailHtml } from "@/features/mail/utils/sanitizeEmailHtml";

interface EmailBodyProps {
  html: string;
  /** A mail someone sent, on the white page its own colours were chosen for. */
  isPaper?: boolean;
}

/** An email's HTML in a shadow root: its styles stay its own, and take the host's text colour. */
export function EmailBody({ html, isPaper = false }: Readonly<EmailBodyProps>) {
  const content = sanitizeEmailHtml(html);
  const attach = useCallback(
    (host: HTMLDivElement | null) => {
      if (!host) return;
      const root = host.shadowRoot ?? host.attachShadow({ mode: "open" });
      const wrapper = document.createElement("div");
      wrapper.innerHTML = content;
      root.replaceChildren(wrapper);
    },
    [content],
  );
  return (
    <div
      ref={attach}
      className={
        isPaper ? "w-full rounded-lg bg-sheet p-4 text-on-bright" : undefined
      }
    />
  );
}
