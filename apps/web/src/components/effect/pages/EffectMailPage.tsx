"use client";

import { MailPage } from "@heygaia/effect-ui/pages/mail/MailPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMailPage({ apiBaseUrl }: { apiBaseUrl: string }) {
  const props = useMemo(() => ({}), []);

  return (
    <EffectRoot component={MailPage} props={props} apiBaseUrl={apiBaseUrl} />
  );
}
