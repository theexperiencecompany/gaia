"use client";

import { Checkbox, Separator } from "@heroui/react";
import { CheckmarkCircle02Icon } from "@icons";
import type { ConsentPromptResponse } from "@shared/api/generated";
import { surfaceVariants } from "@shared/cards/surface";
import { ACCESS_LABELS } from "@shared/settings";
import { separatorVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import type { ConsentDecision } from "../types";
import { allowsFor } from "../utils";
import { AllowedAreas } from "./AllowedAreas";
import { AppIdentityHeader } from "./AppIdentityHeader";
import { ProRequirement } from "./ProRequirement";

interface ConsentCardProps {
  prompt: ConsentPromptResponse;
  canOfferWrite: boolean;
  allowWrite: boolean;
  onAllowWriteChange: (allowWrite: boolean) => void;
  onDecide: (decision: ConsentDecision) => void;
  pendingDecision: ConsentDecision | null | undefined;
}

export function ConsentCard({
  prompt,
  canOfferWrite,
  allowWrite,
  onAllowWriteChange,
  onDecide,
  pendingDecision,
}: Readonly<ConsentCardProps>) {
  const isDeciding = Boolean(pendingDecision);
  const { app } = prompt;

  return (
    <div
      className={surfaceVariants({ size: "lg", className: "flex flex-col" })}
    >
      <AppIdentityHeader app={app} />

      <Separator className={separatorVariants({ surface: "raised" })} />

      <div className="flex flex-col gap-3 py-5">
        <div
          className={surfaceVariants({
            tone: "inset",
            size: "sm",
            className: "flex flex-col gap-1",
          })}
        >
          <div className="flex items-center gap-2">
            <CheckmarkCircle02Icon className="size-4 text-success" />
            <span className="text-sm font-medium">Read your GAIA</span>
          </div>
          <p className="text-xs text-ink-muted">
            Search and read what GAIA can see for you. Always included.
          </p>
          <AllowedAreas areas={allowsFor(prompt, "read")} />
        </div>

        {canOfferWrite && (
          <div
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className: "flex flex-col gap-1",
            })}
          >
            <Checkbox
              isSelected={allowWrite}
              onChange={onAllowWriteChange}
              isDisabled={isDeciding}
            >
              <Checkbox.Content>
                <Checkbox.Control>
                  <Checkbox.Indicator />
                </Checkbox.Control>
                <span className="text-sm font-medium">Allow changes</span>
              </Checkbox.Content>
            </Checkbox>
            <p className="text-xs text-ink-muted">
              Let {app.name} create, edit and send things for you.
            </p>
            <AllowedAreas areas={allowsFor(prompt, "read_write")} />
          </div>
        )}

        {prompt.current_access && (
          <p className="text-xs text-ink-faint">
            {app.name} is already connected with{" "}
            {ACCESS_LABELS[prompt.current_access].toLowerCase()} access.
            Allowing replaces it.
          </p>
        )}
      </div>

      <ProRequirement requiresUpgrade={prompt.requires_upgrade} />

      <div className="flex gap-2 pt-5">
        <GaiaButton
          variant="default-soft"
          className="flex-1"
          isPending={pendingDecision === "deny"}
          isDisabled={isDeciding}
          onPress={() => onDecide("deny")}
        >
          Deny
        </GaiaButton>
        <GaiaButton
          variant="primary"
          className="flex-1"
          isPending={pendingDecision === "approve"}
          isDisabled={isDeciding || prompt.requires_upgrade}
          onPress={() => onDecide("approve")}
        >
          Allow
        </GaiaButton>
      </div>
      <p className="pt-3 text-center text-xs text-ink-faint">
        You can disconnect it anytime in Settings.
      </p>
    </div>
  );
}
