"use client";

import { AiBrain01Icon, ArrowRight02Icon } from "@icons";
import { PromoBanner } from "@/components/shared/PromoBanner";

interface MemoryDocsBannerProps {
  onImport: () => void;
}

export function MemoryDocsBanner({
  onImport,
}: Readonly<MemoryDocsBannerProps>) {
  return (
    <PromoBanner
      icon={<AiBrain01Icon className="h-6 w-6 text-accent" />}
      title="How GAIA Remembers"
      description="GAIA learns about you as you talk. Already have memories in ChatGPT or Claude? Bring them with you."
      secondaryActions={[
        {
          label: "Read the guide",
          icon: <ArrowRight02Icon className="h-4 w-4" />,
          href: "https://docs.heygaia.io/guides/memory",
        },
      ]}
      primaryAction={{ label: "Import memories", onPress: onImport }}
    />
  );
}
