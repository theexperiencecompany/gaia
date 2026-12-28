"use client";

import { toErrorEnvelope } from "@shared/api";
import { getSubscriptionRequiredDetail } from "@shared/types/subscription";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { isBackgroundRequest, registerApiErrorHandler } from "@/lib/api/client";
import {
  API_ERROR_CODES,
  HTTP_PAYMENT_REQUIRED,
  HTTP_UNAUTHORIZED,
} from "@/lib/api/errorCodes";
import { useLoginModalStore } from "@/stores/loginModalStore";

/**
 * Answer a visitor whose click on a public page was refused: the plans when they have none,
 * sign-in when their session ended. Only what they did themselves counts; a page's own reads stay quiet.
 */
export function usePublicSiteRefusals(): void {
  const router = useRouter();
  const queryClient = useQueryClient();

  useEffect(
    () =>
      registerApiErrorHandler((error) => {
        const { config, response } = error;
        if (
          !response ||
          config?.method === "get" ||
          isBackgroundRequest(config)
        )
          return;
        if (
          response.status === HTTP_PAYMENT_REQUIRED &&
          getSubscriptionRequiredDetail(response.data)
        ) {
          error.handled = true;
          router.push("/pricing");
          return;
        }
        if (
          toErrorEnvelope(response.data)?.code ===
          API_ERROR_CODES.ACCOUNT_BEING_DELETED
        ) {
          error.handled = true;
          // The app opens on the screen that restores the account.
          router.push("/c");
          return;
        }
        if (
          response.status === HTTP_UNAUTHORIZED &&
          toErrorEnvelope(response.data)?.code ===
            API_ERROR_CODES.NOT_AUTHENTICATED
        ) {
          error.handled = true;
          // The page still shows them signed in until the user is read again.
          void queryClient.refetchQueries({ queryKey: CURRENT_USER_QUERY_KEY });
          useLoginModalStore.getState().openModal();
        }
      }),
    [router, queryClient],
  );
}
