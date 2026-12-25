"use client";

import "@shared/sign-in/style.css";
import { ApiError } from "@shared/api";
import type { SignInHost } from "@shared/sign-in/host.types";
import { mountSignIn } from "@shared/sign-in/mount";
import { explainRefusal, OFFLINE } from "@shared/sign-in/refusals";
import Image from "next/image";
import { useEffect, useRef } from "react";
import { authApi } from "@/features/auth/api/authApi";
import { apiBaseUrl } from "@/lib/api/client";

const FILES = {
  animation: new URL("@shared/sign-in/gaia.riv", import.meta.url).href,
  player: new URL("@rive-app/webgl2/rive.wasm", import.meta.url).href,
};
const FAILED = "That didn’t go through. Try again, or use your email.";
const AFTER_SIGN_IN = "/redirect";

function explain(error: unknown): { ok: false; message: string } {
  const isAnswer = error instanceof ApiError && error.status !== undefined;
  const message = isAnswer
    ? explainRefusal(error.status, error.envelope ?? undefined)
    : OFFLINE;
  return { ok: false, message };
}

/** WorkOS's own login page, or Google's, coming back to where the visitor was going. */
function browserLogin(returnUrl: string | undefined, provider?: "google") {
  const query = new URLSearchParams();
  if (provider) query.set("provider", provider);
  if (returnUrl) query.set("return_url", returnUrl);
  return `${apiBaseUrl}/oauth/login/workos?${query}`;
}

interface SignInCardProps {
  /** Where they were going, already checked to be a page of ours. */
  returnUrl?: string;
  /** They are back from a sign-in elsewhere that did not work. */
  hasFailed: boolean;
}

/** GAIA's sign-in card, the one the desktop app shows. */
export function SignInCard({
  returnUrl,
  hasFailed,
}: Readonly<SignInCardProps>) {
  const card = useRef<HTMLElement>(null);

  useEffect(() => {
    const root = card.current;
    if (!root) return;
    const leaving = new AbortController();
    const host: SignInHost = {
      sendCode: (email) =>
        authApi.sendEmailCode(email).then(() => ({ ok: true }), explain),
      checkCode: (email, code) =>
        authApi
          .signInWithEmailCode(email, code)
          .then(
            ({ is_new_user }) => ({ ok: true, isNewUser: is_new_user }),
            explain,
          ),
      signInWithGoogle: () =>
        window.location.assign(browserLogin(returnUrl, "google")),
      openPage: (page) => window.open(`/${page}`, "_blank", "noopener"),
    };
    mountSignIn({
      root,
      files: FILES,
      host,
      isGoogleElsewhere: false,
      aside: {
        label: "Trouble signing in?",
        act: () => window.location.assign(browserLogin(returnUrl)),
      },
      notice: hasFailed ? FAILED : undefined,
      // A full load: everything the page holds was fetched for somebody signed out.
      onDone: () => window.location.assign(returnUrl ?? AFTER_SIGN_IN),
      signal: leaving.signal,
    }).catch((error: unknown) => {
      // The card works without its animation, which is all that can fail here.
      console.error("[SignInCard] The card stays still:", error);
    });
    return () => leaving.abort();
  }, [returnUrl, hasFailed]);

  return (
    <main ref={card} className="gaia-sign-in has-still">
      <div className="still" aria-hidden="true">
        <div className="glass" />
        <Image
          className="face"
          src="/brand/gaia_face.webp"
          alt=""
          width={172}
          height={172}
          priority
        />
      </div>
    </main>
  );
}
