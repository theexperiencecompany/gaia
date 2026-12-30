"use client";

import { ClipboardIcon, KeyboardIcon } from "@icons";
import { useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { LiveBrowser } from "@/features/browser/hooks/useLiveBrowser";
import { clientLazy } from "@/lib/clientLazy";
import { readClipboardText } from "@/lib/clipboard";

const PasteDialog = clientLazy(() =>
  import("@/features/browser/components/PasteDialog").then((module) => ({
    default: module.PasteDialog,
  })),
);

interface LiveToolsProps {
  live: Pick<LiveBrowser, "openKeyboard" | "paste">;
}

/**
 * What a phone cannot do on a picture of a page: paste into it, and raise the keyboard for a
 * field a tap did not open it on, one inside another site's frame, which the host cannot see.
 */
export function LiveTools({ live }: Readonly<LiveToolsProps>) {
  const [pasting, setPasting] = useState(false);
  const paste = async () => {
    const text = await readClipboardText();
    if (text === null) setPasting(true);
    else if (text) live.paste(text);
  };
  return (
    <div className="flex items-center gap-2">
      <GaiaButton size="sm" variant="default-soft" onPress={() => void paste()}>
        <ClipboardIcon className="size-4" />
        Paste
      </GaiaButton>
      <GaiaButton
        size="sm"
        variant="default-soft"
        isIconOnly
        aria-label="Open the keyboard"
        onPress={live.openKeyboard}
      >
        <KeyboardIcon className="size-4" />
      </GaiaButton>
      {pasting && (
        <PasteDialog onText={live.paste} onClose={() => setPasting(false)} />
      )}
    </div>
  );
}
