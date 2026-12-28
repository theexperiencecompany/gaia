import { useEffect, useEffectEvent } from "react";
import { useMemoryImport } from "@/features/memory/stores/memoryImportStore";

/** Read the memories again when an import has ended. */
export function useOnMemoriesImported(read: () => unknown) {
  const onImported = useEffectEvent(read);
  useEffect(
    () =>
      useMemoryImport.subscribe((now, before) => {
        if (now.importsEnded !== before.importsEnded) onImported();
      }),
    [],
  );
}
