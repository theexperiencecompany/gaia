"use client";

import type { AskFile } from "@shared/api/generated";
import { useQuery } from "@tanstack/react-query";
import { createContext, useContext, useEffect, useState } from "react";

import { askLinkApi } from "@/features/tasks/api/askLinkApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import type { FileEdits } from "@/features/tasks/model/askEdits.types";
import { saveBlob } from "@/lib/saveBlob";
import { toast } from "@/lib/toast";

/** The token of the link a card was opened from; unset where somebody is signed in. */
export const AskTokenContext = createContext<string | undefined>(undefined);

interface AskFilesScope {
  taskId: string;
  /** Unset where the files can only be looked at. */
  edits?: FileEdits;
}

/** The ask its files are on. */
export const AskFilesContext = createContext<AskFilesScope | null>(null);

export function useAskFilesScope(): AskFilesScope {
  const scope = useContext(AskFilesContext);
  if (!scope) throw new Error("A file of an ask is shown inside AskContent");
  return scope;
}

/** How a file of this ask is read, by whoever is looking at it. */
function useReader({ id }: AskFile) {
  const token = useContext(AskTokenContext);
  const { taskId } = useAskFilesScope();
  return {
    taskId,
    whole: () =>
      token === undefined
        ? tasksApi.askFile(taskId, id)
        : askLinkApi.file(token, taskId, id),
    pages: (most?: number) =>
      token === undefined
        ? tasksApi.askFilePages(taskId, id, most)
        : askLinkApi.filePages(token, taskId, id, most),
  };
}

/** A document's first pages, or the image it is, as pictures. */
export function useAskFilePages(file: AskFile, most?: number) {
  const { taskId, pages } = useReader(file);
  return useQuery({
    queryKey: taskKeys.askFilePages(taskId, file.id, most),
    queryFn: () => pages(most),
    // A file on an ask stays the file it was asked with.
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });
}

/** An address inside this page that holds a file's bytes, for as long as it is looked at. */
export function useAskFileUrl(file: AskFile) {
  const { taskId, whole } = useReader(file);
  const { data, isError } = useQuery({
    queryKey: taskKeys.askFile(taskId, file.id),
    queryFn: whole,
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });
  const [url, setUrl] = useState<string>();
  useEffect(() => {
    if (!data) return;
    const made = URL.createObjectURL(data);
    setUrl(made);
    return () => {
      setUrl(undefined);
      URL.revokeObjectURL(made);
    };
  }, [data]);
  return { url, hasFailed: isError };
}

/** Saves a file nothing here can show. */
export function useSaveAskFile(file: AskFile) {
  const { whole } = useReader(file);
  return async () => {
    try {
      saveBlob(await whole(), file.name);
    } catch {
      toast.error("That file didn't open. Try again.");
    }
  };
}
