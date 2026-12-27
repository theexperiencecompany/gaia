"use client";

import { useQuery } from "@tanstack/react-query";
import { createContext, useContext } from "react";

import { askLinkApi } from "@/features/tasks/api/askLinkApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";
import { tasksApi } from "@/features/tasks/api/tasksApi";
import { AskTokenContext } from "@/features/tasks/hooks/useAskFiles";
import type { AskingTask } from "@/features/tasks/model/askModel.types";

type Faces = Readonly<Record<string, string>>;
const NOBODY: Faces = {};

/** The faces of the people on the ask that is shown. */
export const AskFacesContext = createContext<Faces>(NOBODY);

/** What the people an ask names look like, by their address; empty until it is known, and for whoever has no picture. */
export function useAskFaces({ id, ask }: AskingTask): Faces {
  const token = useContext(AskTokenContext);
  const { data } = useQuery({
    queryKey: taskKeys.askFaces(id),
    queryFn: () =>
      token === undefined ? tasksApi.askFaces(id) : askLinkApi.faces(token, id),
    enabled: ask.mail != null || ask.draft != null || ask.actions.length > 0,
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });
  return data?.faces ?? NOBODY;
}
