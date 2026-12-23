"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { taskKeys } from "@/features/tasks/api/queryKeys";
import { wsManager } from "@/lib/websocket/WebSocketManager";

/** The push the server sends after any of the user's tasks changed. */
const TASKS_CHANGED_EVENT = "tasks.changed";

/** Re-reads the tasks on screen when one changed; a (re)connect does too, since a push may have been missed. */
export function useTasksWebSocket(): void {
  const queryClient = useQueryClient();

  useEffect(() => {
    const refresh = () => {
      void queryClient.invalidateQueries({ queryKey: taskKeys.all });
    };
    wsManager.on(TASKS_CHANGED_EVENT, refresh);
    wsManager.onConnect(refresh);
    return () => {
      wsManager.off(TASKS_CHANGED_EVENT, refresh);
      wsManager.offConnect(refresh);
    };
  }, [queryClient]);
}
