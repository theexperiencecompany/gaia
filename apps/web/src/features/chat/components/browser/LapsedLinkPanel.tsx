"use client";

import { Spinner } from "@heroui/react";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { browserApi } from "@/features/browser/api/browserApi";

/**
 * What a chat app's live link shows once it ran out while GAIA still waits on
 * the user. The new link goes to their chat, never to this page: an old link
 * must not open the browser again by itself.
 */
export function LapsedLinkPanel({ code }: Readonly<{ code: string }>) {
  const [state, setState] = useState<"idle" | "asking" | "asked">("idle");

  const reopen = async () => {
    setState("asking");
    try {
      await browserApi.reopenLapsedLink(code);
      setState("asked");
    } catch {
      // The API client has shown why; the button is offered again.
      setState("idle");
    }
  };

  return (
    <main className="flex min-h-0 flex-1 flex-col items-center justify-center gap-5 px-6 pb-16 text-center">
      <div className="flex max-w-xs flex-col gap-2">
        <h1 className="text-lg font-semibold text-ink-strong">
          {state === "asked" ? "Check your chat" : "This link expired"}
        </h1>
        <p className="text-sm leading-relaxed text-ink-muted">
          {state === "asked"
            ? "GAIA is reopening the browser and will send you a new link there."
            : "GAIA still needs you for this step. Reopen the browser and GAIA will send a new link to your chat. You may need to type passwords again."}
        </p>
      </div>
      {state !== "asked" && (
        <GaiaButton isPending={state === "asking"} onPress={reopen}>
          {state === "asking" && <Spinner size="sm" color="current" />}
          Reopen browser
        </GaiaButton>
      )}
    </main>
  );
}
