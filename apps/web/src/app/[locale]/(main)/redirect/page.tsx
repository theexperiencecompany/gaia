"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { StillCard } from "@/features/auth/components/StillCard";
import { LOGIN_PATH } from "@/features/auth/constants";
import { currentUserQueryOptions } from "@/features/auth/hooks/useCurrentUser";
import { setupStatusQueryOptions } from "@/features/settings/hooks/useSetupStatus";
import { opensSetupWizard } from "@/features/setup-wizard/utils/setupWizardRoute";
import { isSelfhostWeb } from "@/lib/selfhost";
import { toast } from "@/lib/toast";

export default function RedirectPage() {
  const router = useRouter();
  const queryClient = useQueryClient();

  useEffect(() => {
    const handleRedirect = async () => {
      const params = new URLSearchParams(window.location.search);
      // Check for OAuth errors
      const oauthError = params.get("oauth_error");
      const oauthSuccess = params.get("oauth_success");

      if (oauthSuccess === "true") {
        // Show success toast for successful OAuth connection
        toast.success("Integration connected successfully!");
        // Stay on current page or redirect to integrations page
        // The frontend will automatically refresh integration status
        return;
      }

      if (oauthError) {
        // Handle OAuth errors with appropriate toasts
        switch (oauthError) {
          case "cancelled":
            toast.error(
              "Authentication was cancelled. Please try again to connect your account.",
            );
            break;
          case "access_denied":
            toast.error(
              "Access was denied. Please grant the necessary permissions to continue.",
            );
            break;
          case "no_code":
            toast.error(
              "Authentication failed. No authorization code received.",
            );
            break;
          case "invalid_state":
            toast.error(
              "Authentication session expired or invalid. Please try again.",
            );
            break;
          case "user_mismatch":
            toast.error(
              "Authentication security error. Please log out and try again.",
            );
            break;
          case "failed":
            toast.error("Authentication failed. Please try again.");
            break;
          default:
            toast.error(
              `Authentication failed: ${oauthError}. Please try again.`,
            );
        }

        // The sign-in card shows no toasts: it says for itself that it failed.
        router.replace(`${LOGIN_PATH}?error=1`);
        return;
      }

      // Self-host: the admin lands in the setup wizard while it is still owed.
      // Hosted GAIA has no setup surface to ask.
      if (isSelfhostWeb()) {
        try {
          const [setupStatus, user] = await Promise.all([
            queryClient.fetchQuery(setupStatusQueryOptions),
            queryClient.fetchQuery(currentUserQueryOptions),
          ]);
          if (opensSetupWizard(setupStatus, user.role)) {
            router.replace("/setup");
            return;
          }
        } catch (error) {
          console.error("Failed to fetch setup status:", error);
          toast.error(
            "Couldn't check your instance's setup status — continuing to the app.",
          );
        }
      }

      // Default redirect to main app if no specific parameters
      router.replace("/c");
    };

    // Add a small delay to ensure the page has rendered before showing toast
    const timer = setTimeout(handleRedirect, 100);

    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <StillCard>
      <section>
        <h1>You’re in</h1>
        <p role="status">Let’s go.</p>
      </section>
    </StillCard>
  );
}
