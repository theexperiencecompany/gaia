import { Box, Paragraph, Text } from "@card-kit";
import { Alert01Icon, CheckmarkCircle02Icon, Clock01Icon } from "@icons";
import type { ReactNode } from "react";

const PRO_BENEFITS = [
  "Much higher limits on every feature",
  "Unlimited chat messages",
  "Priority responses and faster processing",
];

interface LimitExplanationProps {
  message: string | null;
  children: ReactNode;
}

/** What happened: the backend's copy wins when sent (it names the limit that bound), else the generic copy. */
function LimitExplanation({
  message,
  children,
}: Readonly<LimitExplanationProps>) {
  return (
    <Paragraph className="text-xs leading-relaxed text-zinc-400">
      {message ?? children}
    </Paragraph>
  );
}

interface UpgradeRequiredBodyProps {
  featureName: string;
  planName: string;
  message: string | null;
}

/** Plan-gated feature: explain the gate, then sell the plan. */
export function UpgradeRequiredBody({
  featureName,
  planName,
  message,
}: Readonly<UpgradeRequiredBodyProps>) {
  return (
    <>
      <LimitExplanation message={message}>
        <Text className="font-medium text-zinc-200">{featureName}</Text> is a{" "}
        <Text className="font-medium text-warning-400">{planName}</Text> feature
        and isn&apos;t included in your current plan. Upgrade to unlock it and
        get significantly higher limits across every feature.
      </LimitExplanation>

      {/* Benefits */}
      <Box className="flex flex-col gap-1.5">
        {PRO_BENEFITS.map((benefit) => (
          <Box key={benefit} className="flex items-start gap-2">
            <CheckmarkCircle02Icon className="mt-0.5 size-3.5 shrink-0 text-accent" />
            <Text className="text-xs text-zinc-400">{benefit}</Text>
          </Box>
        ))}
      </Box>
    </>
  );
}

interface DailyLimitBodyProps {
  featureName: string;
  showUpgradeNudge: boolean;
  resetInfo: { label: string; detail: string } | null;
  message: string | null;
}

/** Usage cap: say what bound and when it lifts, and nudge only when there is a tier above. */
export function DailyLimitBody({
  featureName,
  showUpgradeNudge,
  resetInfo,
  message,
}: Readonly<DailyLimitBodyProps>) {
  return (
    <>
      <LimitExplanation message={message}>
        You&apos;ve used all your{" "}
        <Text className="font-medium text-zinc-200">{featureName}</Text> calls
        for today. Your limit will automatically reset — no action needed.
      </LimitExplanation>

      {/* Reset time block */}
      {resetInfo && (
        <Box className="flex items-center gap-3 rounded-xl bg-zinc-700 px-3 py-2.5">
          <Clock01Icon className="size-4 shrink-0 text-zinc-400" />
          <Box className="flex flex-col gap-0.5">
            <Text className="text-xs font-medium text-zinc-200">
              {resetInfo.label}
            </Text>
            <Text className="text-[11px] text-zinc-400">
              {resetInfo.detail}
            </Text>
          </Box>
        </Box>
      )}

      {showUpgradeNudge && (
        <Box className="flex items-start gap-2 px-3">
          <Alert01Icon className="mt-0.5 size-3.5 shrink-0 text-zinc-400" />
          <Paragraph className="text-xs text-zinc-400">
            Need more? Upgrade to{" "}
            <Text className="font-medium text-zinc-300">Pro</Text> for much
            higher limits on {featureName} and every other feature.
          </Paragraph>
        </Box>
      )}
    </>
  );
}
