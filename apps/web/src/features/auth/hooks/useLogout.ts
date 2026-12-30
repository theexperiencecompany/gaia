import { useQueryClient } from "@tanstack/react-query";
import { del } from "idb-keyval";
import { useRouter } from "next/navigation";
import { useCallback } from "react";
import { DESKTOP_LOGIN_PATH } from "@/features/auth/constants";
import { useElectron } from "@/hooks/useElectron";
import { resetUser } from "@/lib/analytics";
import { authApi } from "../api/authApi";
import { loginHref } from "../utils/loginHref";

const loadLogoutChatDeps = async () => {
  const [tempResult, dbResult] = await Promise.allSettled([
    import("@/features/chat/live/temporaryChat"),
    import("@/lib/db/chatDb"),
  ]);
  if (tempResult.status === "rejected") {
    console.error(
      "Error loading temporaryChat during logout:",
      tempResult.reason,
    );
  }
  if (dbResult.status === "rejected") {
    console.error("Error loading chatDb during logout:", dbResult.reason);
  }
  return {
    temporaryChats:
      tempResult.status === "fulfilled"
        ? tempResult.value.temporaryChats
        : null,
    db: dbResult.status === "fulfilled" ? dbResult.value.db : null,
  };
};

export const useLogout = () => {
  const queryClient = useQueryClient();
  const router = useRouter();
  const { isElectron } = useElectron();

  const clearAllStorage = useCallback(async () => {
    const { temporaryChats, db } = await loadLogoutChatDeps();
    temporaryChats?.end();
    // 1. Close all database connections first
    if (db) {
      try {
        db.close();
      } catch (error) {
        console.error("Error closing db:", error);
      }
    }

    // 2. Clear React Query (returns promises)
    await Promise.allSettled([
      queryClient.cancelQueries(), // Cancel in-flight queries first
      queryClient.clear(),
      del("reactQuery"),
    ]);

    // 3. Clear chat database
    if (db) {
      try {
        await db.clearAll();
      } catch (error) {
        console.error("Error clearing chat db:", error);
      }
    }

    // 4. Clear synchronous storage
    try {
      sessionStorage.clear();
      localStorage.clear();
    } catch (error) {
      console.error("Error clearing storage:", error);
    }

    // 5. Delete all IndexedDB databases
    try {
      const databases = await indexedDB.databases();

      const deletePromises: Promise<void>[] = [];
      for (const dbInfo of databases) {
        const name = dbInfo.name;
        if (!name) continue; // Filter out undefined names

        deletePromises.push(
          new Promise<void>((resolve, reject) => {
            const request = indexedDB.deleteDatabase(name);

            request.onerror = () => {
              console.error(`Error deleting database: ${name}`, request.error);
              reject(
                request.error ??
                  new Error(`Could not delete database: ${name}`),
              );
            };

            request.onblocked = () => {
              console.warn(`Blocked deleting database: ${name}`);
              // Still resolve because we tried
              resolve();
            };

            request.onsuccess = () => {
              resolve();
            };
          }),
        );
      }

      await Promise.allSettled(deletePromises);
    } catch (error) {
      console.error("Error deleting IndexedDB databases:", error);
    }
  }, [queryClient]);

  /** Sign out; with returnUrl (switching accounts), sign in again and come back to it. */
  const logout = useCallback(
    async (returnUrl?: string) => {
      try {
        await authApi.logout(returnUrl);
      } catch (error) {
        console.error("Logout API error:", error);
      }

      await clearAllStorage();

      // Logout is tracked server-side (POST /user/logout emits
      // user:logged_out with the stable distinct_id). Emitting here too would
      // double-count every logout, so just reset the client identity.
      resetUser();

      // Fallback redirect if authApi.logout doesn't (no logout_url) — in
      // Electron, (landing) has no ElectronRouteGuard to bounce logged-out
      // users, so desktop goes to the desktop login screen instead of "/".
      if (returnUrl) router.push(loginHref(returnUrl));
      else router.push(isElectron ? DESKTOP_LOGIN_PATH : "/");
    },
    [clearAllStorage, router, isElectron],
  );

  return { logout };
};
