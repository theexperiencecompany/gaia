"use client";

import { Chip } from "@heroui/react";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { IntegrationIcon } from "@/features/integrations/components/IntegrationIcon";
import { toast } from "@/lib/toast";
import type { ReconnectActionItem } from "./fixtures";

interface ReconnectCardProps {
  item: ReconnectActionItem;
}

/** Prototype stand-in for the real connect prompt; 8b reuses IntegrationConnectionPrompt. */
export function ReconnectCard({ item }: ReconnectCardProps) {
  return (
    <div className="w-full max-w-md rounded-2xl bg-zinc-800 p-4 text-white">
      <div className="flex items-start gap-3">
        <IntegrationIcon integrationId={item.integrationId} size={24} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <span className="text-sm font-medium">{item.integrationName}</span>
            <Chip size="sm" variant="soft" color="danger">
              Disconnected
            </Chip>
          </div>
          <p className="mt-1 text-xs leading-relaxed text-zinc-400">
            {item.detail}
          </p>
        </div>
      </div>
      <GaiaButton
        fullWidth
        className="mt-4"
        onPress={() =>
          toast.info("Dev fixture: this would open the PostHog sign-in")
        }
      >
        Reconnect {item.integrationName}
      </GaiaButton>
    </div>
  );
}
