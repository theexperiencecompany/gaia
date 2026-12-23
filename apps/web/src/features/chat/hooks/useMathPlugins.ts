"use client";

import { useEffect, useState } from "react";
import type { PluginConfig } from "streamdown";

const MATH_DELIMITER = "$$";

// Kept once loaded, so every later formula renders on its first paint.
let loaded: PluginConfig | undefined;

/** The markdown plugins that typeset math, loaded when content first holds a formula; undefined until then. */
export function useMathPlugins(content: string): PluginConfig | undefined {
  const [plugins, setPlugins] = useState(loaded);
  const needed = !plugins && content.includes(MATH_DELIMITER);

  useEffect(() => {
    if (!needed) return;
    let cancelled = false;
    const load = async () => {
      const { MATH_PLUGINS } = await import("@/features/chat/utils/mathPlugin");
      loaded = MATH_PLUGINS;
      if (!cancelled) setPlugins(MATH_PLUGINS);
    };
    // Not caught: a missing chunk is lib/chunkErrorRecovery's, which listens for the unhandled rejection.
    void load();
    return () => {
      cancelled = true;
    };
  }, [needed]);

  return plugins;
}
