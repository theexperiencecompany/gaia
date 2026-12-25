"use client";

import "@shared/sign-in/style.css";
import * as code from "@gaia/mascot-player";
import { ApiError } from "@shared/api";
import type { ServerHost, SignInHost } from "@shared/sign-in/host.types";
import { mountSignIn } from "@shared/sign-in/mount";
import { explainRefusal, OFFLINE } from "@shared/sign-in/refusals";
import { type Ways, wayInHtml } from "@shared/sign-in/way-in";
import Image from "next/image";
import { type ReactNode, type Ref, useEffect, useRef } from "react";
import { preload } from "react-dom";
import { authApi } from "@/features/auth/api/authApi";
import { TRANSPORT_FAILURE_STATUS } from "@/lib/api/outcome";

const FILES = {
  animation: new URL("@shared/sign-in/gaia.riv.gz", import.meta.url).href,
  player: {
    code,
    wasm: new URL("@gaia/mascot-player/player.wasm", import.meta.url).href,
  },
};

function explain(error: unknown): { ok: false; message: string } {
  const isAnswer =
    error instanceof ApiError && error.status !== TRANSPORT_FAILURE_STATUS;
  const message = isAnswer
    ? explainRefusal(error.status, error.envelope ?? undefined)
    : OFFLINE;
  return { ok: false, message };
}

const HOST: SignInHost = {
  sendCode: (email) =>
    authApi.sendEmailCode(email).then(() => ({ ok: true }), explain),
  checkCode: (email, code) =>
    authApi
      .signInWithEmailCode(email, code)
      .then(
        ({ is_new_user }) => ({ ok: true, isNewUser: is_new_user }),
        explain,
      ),
};

/** GAIA on its card with nothing moving yet, and whatever is written on it. */
export function StillCard({
  ref,
  children,
}: Readonly<{ ref?: Ref<HTMLDivElement>; children?: ReactNode }>) {
  return (
    <div ref={ref} className="gaia-sign-in has-still">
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
      <div className="words">{children}</div>
    </div>
  );
}

interface GaiaCardProps {
  ways: Ways;
  /** Said under the title instead of the usual line. */
  line?: string | undefined;
  /** Start by asking for a server instead of a sign-in. */
  server?: { host: ServerHost; onBack: () => void } | undefined;
  /** Where to go once they are in. */
  next: string;
}

/** GAIA's sign-in card, the one the desktop app shows. `ways` and `server` must keep their identity. */
export function GaiaCard({
  ways,
  line,
  server,
  next,
}: Readonly<GaiaCardProps>) {
  const card = useRef<HTMLDivElement>(null);
  // The animation is most of the page's weight: it starts with the page, behind what the card needs.
  for (const file of [FILES.animation, FILES.player.wasm])
    preload(file, {
      as: "fetch",
      crossOrigin: "anonymous",
      fetchPriority: "low",
    });

  useEffect(() => {
    const root = card.current;
    if (!root) return;
    const leaving = new AbortController();
    mountSignIn({
      root,
      files: FILES,
      host: HOST,
      ways,
      server,
      // A full load: everything the page holds was fetched for somebody signed out.
      onDone: () => window.location.assign(next),
      signal: leaving.signal,
    }).catch((error: unknown) => {
      // The card works without its animation, which is all that can fail here.
      console.error("[GaiaCard] The card stays still:", error);
    });
    return () => leaving.abort();
  }, [ways, server, next]);

  return (
    <StillCard ref={card}>
      {!server && (
        <section
          // biome-ignore lint/security/noDangerouslySetInnerHtml: our own markup; way-in.ts escapes what goes into it
          dangerouslySetInnerHTML={{ __html: wayInHtml(ways, line) }}
        />
      )}
    </StillCard>
  );
}
