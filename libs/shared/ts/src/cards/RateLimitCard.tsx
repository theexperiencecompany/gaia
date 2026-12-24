import {
  Box,
  Button,
  Chip,
  Separator,
  separatorVariants,
  Text,
} from "@card-kit";
import { Clock01Icon, UploadCircle01Icon } from "@icons";
import type { RateLimitCardData } from "../api/generated";
import { DailyLimitBody, UpgradeRequiredBody } from "./RateLimitCardBody";
import { useRateLimitCard } from "./useRateLimitCard";

interface RateLimitCardProps {
  data: RateLimitCardData;
}

export function RateLimitCard({ data }: Readonly<RateLimitCardProps>) {
  const {
    message,
    isUpgradeRequired,
    showUpgradeNudge,
    resetInfo,
    featureName,
    planName,
    showFooter,
    subtitle,
    openPlans,
  } = useRateLimitCard(data);

  return (
    <Box className="flex w-full max-w-md flex-col gap-0 rounded-3xl bg-zinc-800 backdrop-blur-lg overflow-hidden">
      {/* Header */}
      <Box className="flex items-start justify-between gap-3 p-4 pb-3">
        <Box className="flex items-center gap-3">
          <Box
            className={`flex size-10 shrink-0 items-center justify-center rounded-xl ${isUpgradeRequired ? "bg-warning/15" : "bg-red-500/15"}`}
          >
            {isUpgradeRequired ? (
              <UploadCircle01Icon className="size-5 text-warning-500" />
            ) : (
              <Clock01Icon className="size-5 text-red-400" />
            )}
          </Box>

          <Box className="flex flex-col gap-0.5">
            <Text className="text-sm font-semibold leading-tight text-zinc-100">
              {featureName}
            </Text>
            <Text className="text-xs text-zinc-500">{subtitle}</Text>
          </Box>
        </Box>

        <Chip
          size="sm"
          variant="soft"
          color={isUpgradeRequired ? "warning" : "danger"}
          className="shrink-0 text-xs font-semibold"
        >
          {isUpgradeRequired ? planName : "Limit Hit"}
        </Chip>
      </Box>

      <Separator className={separatorVariants({ surface: "raised" })} />

      {/* Body */}
      <Box className="flex flex-col gap-3 p-4">
        {isUpgradeRequired ? (
          <UpgradeRequiredBody
            featureName={featureName}
            planName={planName}
            message={message}
          />
        ) : (
          <DailyLimitBody
            featureName={featureName}
            showUpgradeNudge={showUpgradeNudge}
            resetInfo={resetInfo}
            message={message}
          />
        )}
      </Box>

      {showFooter && (
        <>
          <Separator className={separatorVariants({ surface: "raised" })} />

          {/* Footer CTA */}
          <Box className="p-3">
            <Button
              size="sm"
              shape="md"
              variant={isUpgradeRequired ? "primary" : "accent-soft"}
              onPress={openPlans}
              className="w-full font-medium"
            >
              {isUpgradeRequired ? `Upgrade to ${planName}` : "View Plans"}
            </Button>
          </Box>
        </>
      )}
    </Box>
  );
}
