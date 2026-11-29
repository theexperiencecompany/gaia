"use client";

import type { Component } from "@effect/ui";
import {
  type PaymentProps,
  PaymentSuccessPage,
} from "@heygaia/effect-ui/pages/marketing/PaymentSuccessPage";
import { useMemo } from "react";
import { EffectRoot } from "@/components/effect/EffectRoot";

/** Client adapter: the page component is a function, so it must be imported
 * inside the client bundle rather than passed from a Server Component. */
export function EffectMarketingPaymentSuccessPage({
  apiBaseUrl,
  subscriptionId,
}: {
  apiBaseUrl: string;
  subscriptionId: PaymentProps["subscriptionId"];
}) {
  const props = useMemo<Component.Props<typeof PaymentSuccessPage>>(
    () => ({ subscriptionId }),
    [subscriptionId],
  );

  return (
    <EffectRoot
      component={PaymentSuccessPage}
      props={props}
      apiBaseUrl={apiBaseUrl}
    />
  );
}
