"use client";

import { ButtonGroup, Skeleton, Tooltip } from "@heroui/react";
import { Copy01Icon, LinkSquare02Icon } from "@icons";
import {
  CONNECT_ACTION_LABEL,
  integrationConnectionState,
} from "@shared/utils";
import { useEffect, useMemo, useState } from "react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { HoloCardEditor } from "@/components/ui/holo-card/HoloCardEditor";
import type { HoloCardDisplayData } from "@/components/ui/holo-card/types";
import { useIntegrations } from "@/features/integrations/hooks/useIntegrations";
import {
  type HoloCardData,
  holoCardApi,
} from "@/features/onboarding/api/holoCardApi";
import { SettingsPage } from "@/features/settings/components/ui/SettingsPage";
import { track } from "@/lib/analytics";
import { copyWithFeedback } from "@/lib/clipboard";
import { toast } from "@/lib/toast";

export default function ProfileCardSettings() {
  const [holoCardData, setHoloCardData] = useState<HoloCardData | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const { connectIntegration, getIntegrationStatus } = useIntegrations();
  const gmailState = integrationConnectionState(
    getIntegrationStatus("gmail")?.status,
  );

  useEffect(() => {
    const fetchData = async () => {
      try {
        const data = await holoCardApi.getMyHoloCard();
        setHoloCardData(data);
      } catch (error) {
        console.error("Failed to fetch holo card data:", error);
      } finally {
        setIsLoading(false);
      }
    };

    fetchData();
  }, []);

  const handleCopyLink = async () => {
    const holoCardId = holoCardData?.holo_card_id;
    if (!holoCardId) return;
    const url = `${window.location.origin}/profile/${holoCardId}`;
    if (!(await copyWithFeedback(url))) return;
    track("profile:link_copied", { holo_card_id: holoCardId });
    toast.success("Profile link copied to clipboard!");
  };

  const handleOpenProfile = () => {
    if (!holoCardData?.holo_card_id) return;
    const url = `/profile/${holoCardData.holo_card_id}`;
    window.open(url, "_blank");
  };

  const handleConnectGmail = async () => {
    try {
      await connectIntegration("gmail");
      // Refetch HoloCard data after successful connection
      const data = await holoCardApi.getMyHoloCard();
      setHoloCardData(data);
    } catch (error) {
      // Error handling is done in the hook
      console.error("Failed to connect Gmail:", error);
    }
  };

  // Memoized on `holoCardData` so identity is stable across unrelated
  // re-renders (integration polling, etc.) — HoloCardEditor's render-phase
  // reset keys on identity and would otherwise clobber an in-progress overlay pick with the stale value.
  const displayData: HoloCardDisplayData | null = useMemo(
    () =>
      holoCardData
        ? {
            house: holoCardData.house || "bluehaven",
            name: holoCardData.name,
            personality_phrase: holoCardData.personality_phrase ?? "",
            user_bio: holoCardData.user_bio ?? "",
            account_number: holoCardData.account_number,
            member_since: holoCardData.member_since ?? "",
            overlay_color: holoCardData.overlay_color,
            overlay_opacity: holoCardData.overlay_opacity,
            holo_card_id: holoCardData.holo_card_id,
          }
        : null,
    [holoCardData],
  );

  return (
    <SettingsPage>
      {/* Header row with actions */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-sm font-medium text-ink-strong">
            Your GAIA Card
          </h3>
          <p className="mt-0.5 text-xs text-ink-faint">
            A tiny window into you
          </p>
        </div>
        <ButtonGroup>
          <Tooltip>
            <GaiaButton
              aria-label="Copy profile link"
              isIconOnly
              variant="default-soft"
              onPress={handleCopyLink}
              size="sm"
            >
              <Copy01Icon size={16} />
            </GaiaButton>
            <Tooltip.Content>Copy profile link</Tooltip.Content>
          </Tooltip>
          <Tooltip>
            <GaiaButton
              aria-label="Open profile"
              isIconOnly
              variant="default-soft"
              onPress={handleOpenProfile}
              size="sm"
            >
              <LinkSquare02Icon size={16} />
            </GaiaButton>
            <Tooltip.Content>View full profile</Tooltip.Content>
          </Tooltip>
        </ButtonGroup>
      </div>

      {/* Card preview — centered, visual, no row structure needed */}
      <div className="flex justify-center py-4">
        {isLoading ? (
          <Skeleton className="h-[400px] w-[280px] rounded-2xl" />
        ) : displayData ? (
          <div className="flex flex-col items-center gap-4">
            <HoloCardEditor
              initialData={displayData}
              height={500}
              width={370}
            />
            {displayData.user_bio &&
              (displayData.user_bio.startsWith("Connect your Gmail") ||
                displayData.user_bio.startsWith("Processing")) &&
              // Only show button if Gmail is not connected
              gmailState !== "connected" && (
                <GaiaButton onPress={handleConnectGmail} variant="primary">
                  {CONNECT_ACTION_LABEL[gmailState]} Gmail for a more
                  personalized bio
                </GaiaButton>
              )}
          </div>
        ) : null}
      </div>
    </SettingsPage>
  );
}
