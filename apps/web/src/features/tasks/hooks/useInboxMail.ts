"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { inboxApi } from "@/features/tasks/api/inboxApi";
import { taskKeys } from "@/features/tasks/api/queryKeys";

/** The mail in groups as it was last sorted, and again once what came since is sorted too. */
export function useInboxMail() {
  const queryClient = useQueryClient();
  const mail = useQuery({
    queryKey: taskKeys.inboxMail,
    queryFn: inboxApi.mail,
  });
  const [isSorting, setIsSorting] = useState(true);
  useEffect(() => {
    let isOpen = true;
    inboxApi
      .sort()
      .then((sorted) => {
        queryClient.setQueryData(taskKeys.inboxMail, sorted);
        // Many people asking the same became a task of its own.
        void queryClient.invalidateQueries({ queryKey: taskKeys.lists });
      })
      .catch((error: unknown) => {
        // What was sorted before still stands; the client has reported why.
        console.error("Sorting the inbox failed:", error);
      })
      .finally(() => {
        if (isOpen) setIsSorting(false);
      });
    return () => {
      isOpen = false;
    };
  }, [queryClient]);
  return {
    groups: mail.data?.groups ?? [],
    isLoading: mail.isPending,
    isSorting,
  };
}
