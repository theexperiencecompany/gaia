import { Suspense } from "react";
import { ConsentForm } from "@/features/connected-apps/components/ConsentForm";

export default function ConnectedAppConsentPage() {
  return (
    <div className="mx-auto flex w-full max-w-lg flex-col px-6 py-16">
      <Suspense fallback={null}>
        <ConsentForm />
      </Suspense>
    </div>
  );
}
