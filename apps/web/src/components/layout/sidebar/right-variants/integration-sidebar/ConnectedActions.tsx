"use client";

import { Tooltip } from "@heroui/react";
import {
  GlobalIcon,
  LinkSquareIcon,
  RemoveCircleIcon,
  Share08Icon,
} from "@icons";
import type { MyIntegrationItem } from "@shared/api/generated";
import type { GaiaButtonVariant } from "@/components/shared/buttonVariants.types";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { useIntegrationOwnership } from "@/features/integrations/hooks/useIntegrationOwnership";
import { marketplacePath } from "@/features/integrations/lib/marketplaceSlug";

/** The disconnect/remove action; presence decides whether the button renders. */
interface DisconnectAction {
  label: string;
  icon: React.ReactNode;
  isPending: boolean;
  onDisconnect: () => void;
}

/** The publish/unpublish action; presence decides whether the button renders. */
interface PublishAction {
  isPending: boolean;
  onPublish: () => void;
}

interface ConnectedActionsProps {
  integration: MyIntegrationItem;
  /** Collapse buttons to icon-only when three or more actions are visible. */
  useIconOnly: boolean;
  disconnect?: DisconnectAction | null;
  publish?: PublishAction | null;
  onShare: (slug: string) => void;
}

const PUBLISH_TOGGLE = {
  unpublish: {
    label: "Unpublish",
    tooltip: "Unpublish from Marketplace",
    Icon: RemoveCircleIcon,
    variant: "warning-soft",
  },
  publish: {
    label: "Publish",
    tooltip: "Publish to Community Marketplace",
    Icon: GlobalIcon,
    variant: "default-soft",
  },
} as const;

interface ActionButtonProps {
  useIconOnly: boolean;
  label: string;
  tooltip: string;
  icon: React.ReactNode;
  variant: GaiaButtonVariant;
  isPending?: boolean;
  onPress: () => void;
}

function ActionButton({
  useIconOnly,
  label,
  tooltip,
  icon,
  variant,
  isPending = false,
  onPress,
}: ActionButtonProps) {
  return (
    <Tooltip>
      <GaiaButton
        isIconOnly={useIconOnly}
        className="flex-1"
        onPress={onPress}
        isPending={isPending}
        isDisabled={isPending}
        aria-label={label}
        variant={variant}
      >
        {!isPending && icon}
        {!useIconOnly && label}
      </GaiaButton>
      <Tooltip.Content>{tooltip}</Tooltip.Content>
    </Tooltip>
  );
}

/** Actions for a connected integration: marketplace, publish, share, then a quiet disconnect. */
export function ConnectedActions({
  integration,
  useIconOnly,
  disconnect = null,
  publish = null,
  onShare,
}: Readonly<ConnectedActionsProps>) {
  const { isOwnIntegration } = useIntegrationOwnership(integration);
  const publicSlug = integration.isPublic ? integration.slug : null;
  const publishToggle =
    PUBLISH_TOGGLE[integration.isPublic ? "unpublish" : "publish"];

  return (
    <div className="flex w-full gap-2">
      {publicSlug && (
        <Tooltip>
          <LinkButton
            variant="default-soft"
            isIconOnly={useIconOnly}
            className="flex-1"
            href={marketplacePath(publicSlug)}
            aria-label="View on Marketplace"
          >
            <LinkSquareIcon width={18} height={18} className="outline-none!" />
            {!useIconOnly && "View"}
          </LinkButton>
          <Tooltip.Content>View on Marketplace</Tooltip.Content>
        </Tooltip>
      )}

      {isOwnIntegration && publish && (
        <ActionButton
          useIconOnly={useIconOnly}
          label={publishToggle.label}
          tooltip={publishToggle.tooltip}
          icon={
            <publishToggle.Icon
              width={18}
              height={18}
              className="outline-none!"
            />
          }
          variant={publishToggle.variant}
          isPending={publish.isPending}
          onPress={publish.onPublish}
        />
      )}

      {publicSlug && (
        <ActionButton
          useIconOnly={useIconOnly}
          label="Share"
          tooltip="Copy share link to clipboard"
          icon={<Share08Icon width={18} height={18} />}
          variant="default-soft"
          onPress={() => onShare(publicSlug)}
        />
      )}
      {disconnect && (
        <ActionButton
          useIconOnly={useIconOnly}
          label={disconnect.label}
          tooltip={`${disconnect.label} this integration`}
          icon={disconnect.icon}
          variant="danger-soft"
          isPending={disconnect.isPending}
          onPress={disconnect.onDisconnect}
        />
      )}
    </div>
  );
}
