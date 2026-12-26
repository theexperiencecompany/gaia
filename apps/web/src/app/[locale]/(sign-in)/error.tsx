"use client";

import { useEffect } from "react";
import { StillCard } from "@/features/auth/components/StillCard";
import { LOGIN_PATH } from "@/features/auth/constants";
import {
  isChunkLoadError,
  recoverFromChunkError,
} from "@/lib/chunkErrorRecovery";

/** An error page loads with the page it guards: the site's own would bring its buttons and spinner along. */
export default function SignInError({ error }: Readonly<{ error: Error }>) {
  useEffect(() => {
    if (isChunkLoadError(error)) recoverFromChunkError(error);
    else console.error("[SignIn] The page failed:", error);
  }, [error]);

  return (
    <StillCard>
      <section>
        <h1>That didn’t work</h1>
        <p role="alert">Something went wrong on my side.</p>
        <div className="door">
          <a
            className="main"
            href={LOGIN_PATH}
            // This same page again, with the invite or return address it carries.
            onClick={(event) => {
              event.preventDefault();
              window.location.reload();
            }}
          >
            Try again
          </a>
        </div>
      </section>
    </StillCard>
  );
}
