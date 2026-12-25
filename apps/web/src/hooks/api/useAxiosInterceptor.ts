"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useLayoutEffect } from "react";

import { CURRENT_USER_QUERY_KEY } from "@/features/auth/hooks/useCurrentUser";
import { registerApiErrorHandler } from "@/lib/api/client";
import { toast } from "@/lib/toast";
import { processAxiosError } from "@/utils/interceptorUtils";

/**
 * Mount only inside the (main) app shell — landing pages must not surface
 * background-fetch error toasts to anonymous visitors.
 *
 * A layout effect: axios binds a request to the interceptors registered when it
 * is sent, and descendants send their first queries from passive effects that
 * run before this component's own, so those would skip the handler.
 */
export default function useAxiosInterceptor() {
  const router = useRouter();
  const queryClient = useQueryClient();

  useLayoutEffect(
    () =>
      registerApiErrorHandler((error) => {
        try {
          processAxiosError(error, {
            router,
            // One read however many requests were refused at once.
            onAccountLocked: () =>
              void queryClient.refetchQueries(
                { queryKey: CURRENT_USER_QUERY_KEY },
                { cancelRefetch: false },
              ),
          });
        } catch (handlerError) {
          console.error("Error handling axios interceptor:", handlerError);
          toast.error("An unexpected error occurred.");
        }
      }),
    [router, queryClient],
  );
}
