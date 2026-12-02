"use client";

import type { SecretRequestPreview } from "@shared/api/generated";

import { useSecretRequest } from "../hooks/useSecretRequest";
import { SecretRequestCardView } from "./SecretRequestCardView";

interface SecretRequestCardProps {
  secret_request: SecretRequestPreview;
}

/** The secret_request tool card: reads the live request, so a saved or expired one says so. */
export function SecretRequestCard({ secret_request }: SecretRequestCardProps) {
  const state = useSecretRequest({ requestId: secret_request.request_id });
  return <SecretRequestCardView streamed={secret_request} state={state} />;
}
