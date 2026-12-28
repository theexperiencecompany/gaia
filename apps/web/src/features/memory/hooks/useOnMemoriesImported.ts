import { useEffect, useEffectEvent } from "react";
import { useMemoryImport } from "@/features/memory/stores/memoryImportStore";

/** Read the memories again when an import has changed them. */
export function useOnMemoriesImported(read: () => unknown) {
  const onImported = useEffectEvent(read);
  useEffect(
    () =>
      useMemoryImport.subscribe((now, before) => {
        if (now.importsDone !== before.importsDone) onImported();
      }),
    [],
  );
}
