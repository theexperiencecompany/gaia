import { useCallback, useState } from "react";
import type {
  InstructionsResponse,
  UpdateInstructionsRequest,
} from "../api/generated";
import {
  editInstructions,
  type InstructionsEdit,
  viewInstructionsDraft,
} from "../utils/instructionsDraft";

interface InstructionsPorts {
  saved: InstructionsResponse | undefined;
  update: (body: UpdateInstructionsRequest) => Promise<unknown>;
  /** Read the stored instructions again. */
  reload: () => Promise<unknown>;
  /** The revision to save against when a save lost a race to another writer, else null. */
  conflictRevisionOf: (error: unknown) => number | null;
  onSaved: () => void;
  onError: (error: unknown, fallback: string) => void;
}

/**
 * Edit and save one scope's instructions ("global" or an integration id).
 *
 * A save that loses a race to another writer (often GAIA itself) leaves the
 * draft untouched and raises hasConflict; the user then picks loadLatest or keepMine.
 */
export function useInstructionsDraft({
  saved,
  update,
  reload,
  conflictRevisionOf,
  onSaved,
  onError,
}: InstructionsPorts) {
  const [edit, setEdit] =
    useState<InstructionsEdit<InstructionsResponse> | null>(null);
  const [conflictRevision, setConflictRevision] = useState<number | null>(null);
  const { base, value: draft, isDirty } = viewInstructionsDraft(edit, saved);

  const setDraft = useCallback(
    (content: string) =>
      setEdit((previous) => editInstructions(previous, content, saved)),
    [saved],
  );

  const discard = useCallback(() => {
    setEdit(null);
    setConflictRevision(null);
  }, []);

  const commit = async (baseRevision: number): Promise<boolean> => {
    try {
      await update({ content: draft, base_revision: baseRevision });
      discard();
      onSaved();
      return true;
    } catch (error) {
      const current = conflictRevisionOf(error);
      if (current === null) onError(error, "Failed to save instructions");
      else setConflictRevision(current);
      return false;
    }
  };

  return {
    draft,
    setDraft,
    isDirty,
    hasConflict: conflictRevision !== null,
    save: async () => (base ? commit(base.revision) : false),
    keepMine: async () =>
      conflictRevision === null ? false : commit(conflictRevision),
    loadLatest: async () => {
      try {
        await reload();
        discard();
      } catch (error) {
        onError(error, "Failed to load the latest instructions");
      }
    },
    discard,
  };
}
