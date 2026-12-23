"use client";

import { useState } from "react";

import { useAuth } from "@/features/auth/hooks/useAuth";
import { TASKS_PATH } from "@/features/tasks/constants";
import { useKeepTask } from "@/features/tasks/hooks/useTasks";
import { templatesApi } from "@/features/use-cases/api/templatesApi";
import { useRouter } from "@/i18n/navigation";

/** Copies a template into the user's tasks and opens the copy; someone signed out is asked to sign in first. */
export function useCopyTemplate() {
  const [isCopying, setIsCopying] = useState(false);
  const { isAuthenticated, openLoginModal } = useAuth();
  const keep = useKeepTask();
  const router = useRouter();

  const copy = async (slug: string) => {
    if (!isAuthenticated) {
      openLoginModal();
      return;
    }
    if (isCopying) return;
    setIsCopying(true);
    try {
      const task = await templatesApi.copy(slug);
      keep(task);
      router.push(`${TASKS_PATH}/${task.id}`);
    } catch {
      // The API client has said why; the page stays as it was.
    } finally {
      setIsCopying(false);
    }
  };

  return { isCopying, copy };
}
