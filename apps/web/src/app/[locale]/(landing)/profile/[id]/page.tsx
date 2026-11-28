"use client";

import { Button } from "@heroui/button";
import { Skeleton } from "@heroui/skeleton";
import { Tooltip } from "@heroui/tooltip";
import { Share08Icon } from "@icons";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { EffectProfileBranch } from "@/components/effect/EffectAuthBranch";
import { HoloCard } from "@/components/ui/holo-card/HoloCard";
import type { HoloCardDisplayData } from "@/components/ui/holo-card/types";
import { EFFECT_UI_ENABLED } from "@/config/effectUi";
import {
  holoCardApi,
  type PublicHoloCardData,
} from "@/features/onboarding/api/holoCardApi";
import { copyWithFeedback } from "@/lib/clipboard";
import { toast } from "@/lib/toast";

/** The `?effect=1` preview's API origin, the same base the other ports use. */
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "/api/v1/";

const handleShare = async () => {
  if (typeof window === "undefined") return;
  const url = window.location.href;
  if (!(await copyWithFeedback(url))) return;
  toast.success("Profile link copied to clipboard!");
};

export default function ProfilePage() {
  const params = useParams();
  const cardId = params.id as string;
  const effect = useSearchParams().get("effect") === "1" && EFFECT_UI_ENABLED;
  const [holoCardData, setHoloCardData] = useState<PublicHoloCardData | null>(
    null,
  );
  const [isLoading, setIsLoading] = useState(true);

  useEffect(() => {
    if (holoCardData) {
      document.title = `${holoCardData.name} - GAIA Profile`;
    }
  }, [holoCardData]);

  useEffect(() => {
    // The preview paints the card from the Effect page; skip the React fetch.
    if (effect) return;
    // `cancelled` is scoped to this effect run, so a re-run for a new cardId
    // (or unmount) can never write a stale response into state.
    let cancelled = false;
    const fetchProfile = async () => {
      try {
        const data = await holoCardApi.getPublicHoloCard(cardId);
        if (cancelled) return;
        setHoloCardData(data);
      } catch (error) {
        console.error("Failed to fetch profile:", error);
        if (cancelled) return;
        toast.error("Failed to load profile");
      } finally {
        if (!cancelled) {
          setIsLoading(false);
        }
      }
    };

    fetchProfile();
    return () => {
      cancelled = true;
    };
  }, [cardId, effect]);

  if (effect) {
    return <EffectProfileBranch apiBaseUrl={API_BASE_URL} cardId={cardId} />;
  }

  const displayData: HoloCardDisplayData | null = holoCardData
    ? {
        house: holoCardData.house ?? "",
        name: holoCardData.name ?? "",
        personality_phrase: holoCardData.personality_phrase ?? "",
        user_bio: holoCardData.user_bio ?? "",
        account_number: `#${holoCardData.account_number}`,
        member_since: holoCardData.member_since,
        overlay_color: holoCardData.overlay_color || "rgba(0,0,0,0)",
        overlay_opacity: holoCardData.overlay_opacity || 40,
        holo_card_id: cardId,
      }
    : null;

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-black">
      <h1 className="sr-only">
        {holoCardData?.name
          ? `${holoCardData.name} - GAIA Profile`
          : "GAIA Profile"}
      </h1>
      <div className="flex flex-col items-center gap-8">
        {isLoading ? (
          <Skeleton className="h-[500px] w-[350px] rounded-2xl" />
        ) : displayData ? (
          <Suspense fallback={<Skeleton className="h-[500px] w-[350px]" />}>
            <HoloCard
              data={displayData}
              height={600}
              width={400}
              showSparkles={true}
            />
          </Suspense>
        ) : (
          <div className="text-center text-zinc-400">
            <p>Card not found</p>
          </div>
        )}

        {holoCardData && (
          <Tooltip content="Share profile">
            <Button isIconOnly variant="flat" onPress={handleShare} size="sm">
              <Share08Icon size={18} />
            </Button>
          </Tooltip>
        )}
      </div>
    </div>
  );
}
