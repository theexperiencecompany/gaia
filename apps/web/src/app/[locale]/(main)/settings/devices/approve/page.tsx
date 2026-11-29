import { Suspense } from "react";
import { EffectApproveDeviceBranch } from "@/components/effect/EffectUtilityBranch";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import { ApproveDeviceForm } from "@/features/devices/components/ApproveDeviceForm";

interface ApproveDevicePageProps {
  searchParams: Promise<{
    code?: string | string[];
    effect?: string;
  }>;
}

/** `searchParams` surfaces duplicate keys as an array; the form expects one. */
function firstValue(value: string | string[] | undefined): string {
  if (Array.isArray(value)) return value[0] ?? "";
  return value ?? "";
}

export default async function ApproveDevicePage({
  searchParams,
}: Readonly<ApproveDevicePageProps>) {
  const { code, effect } = await searchParams;

  if (effect === "1" && EFFECT_UI_ENABLED) {
    return (
      <EffectApproveDeviceBranch
        apiBaseUrl={process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/"}
        prefilledCode={firstValue(code)}
      />
    );
  }

  return (
    <div className="mx-auto flex w-full max-w-lg flex-col px-6 py-16">
      <Suspense fallback={null}>
        <ApproveDeviceForm />
      </Suspense>
    </div>
  );
}
