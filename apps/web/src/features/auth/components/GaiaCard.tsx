"use client";

import * as code from "@gaia/mascot-player";
import type { ServerHost, SignInHost } from "@shared/sign-in/host.types";
import { mountSignIn } from "@shared/sign-in/mount";
import { OFFLINE } from "@shared/sign-in/refusals";
import { type Ways, wayInHtml } from "@shared/sign-in/way-in";
import { useEffect, useRef } from "react";
import { preload } from "react-dom";
import { StillCard } from "./StillCard";

const FILES = {
  animation: new URL("@shared/sign-in/gaia.riv.gz", import.meta.url).href,
  player: {
    code,
    wasm: new URL("@gaia/mascot-player/player.wasm", import.meta.url).href,
  },
};

// Most people take Google, which is a link: what the emailed code needs is asked for only here.
const loadHost = () => import("../api/signInHost");
const unreachable = () => ({ ok: false as const, message: OFFLINE });

const HOST: SignInHost = {
  sendCode: (email) =>
    loadHost().then(({ sendCode }) => sendCode(email), unreachable),
  checkCode: (email, code) =>
    loadHost().then(({ checkCode }) => checkCode(email, code), unreachable),
};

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
    })
      .catch((error: unknown) => {
        // The card works without its animation, which is all that can fail here.
        console.error("[GaiaCard] The card stays still:", error);
      })
      // Ready before anybody has typed an address. Asked for again if this does not arrive.
      .then(loadHost)
      .catch(console.error);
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
