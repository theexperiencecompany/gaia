"use client";

import { useSecretRequest } from "../hooks/useSecretRequest";
import { SecretLinkView } from "./SecretLinkView";

interface SecretLinkPageProps {
  code: string;
  returnPath: string;
}

/** The page a chat app's short link opens: it reads the request only for the signed-in owner. */
export function SecretLinkPage({ code, returnPath }: SecretLinkPageProps) {
  const state = useSecretRequest({ code });
  return <SecretLinkView state={state} returnPath={returnPath} />;
}
