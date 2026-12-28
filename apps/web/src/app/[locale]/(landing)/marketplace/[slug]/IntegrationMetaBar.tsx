import { Avatar } from "@heroui/react";
import {
  CheckmarkBadge01Icon,
  DateTimeIcon,
  GitForkIcon,
  Key01Icon,
  Tag01Icon,
  UserCircle02Icon,
} from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { getCategoryLabel } from "@shared/integrations";
import { formatDistanceToNow } from "date-fns";
import type { ReactNode } from "react";
import { GaiaWordmark } from "@/components/shared/GaiaWordmark";
import type { PublicIntegrationResponse } from "@/features/integrations/types";

interface IntegrationMetaBarProps {
  integration: PublicIntegrationResponse;
  isNative: boolean;
}

const AUTH_TYPE_LABELS: Record<"oauth" | "bearer", string> = {
  oauth: "OAuth",
  bearer: "API Key",
};

function MetaCard({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        size: "sm",
        pad: "none",
        className: "rounded-4xl flex items-center gap-2 px-4 py-3",
      })}
    >
      {children}
    </div>
  );
}

function CategoryCard({ category }: Readonly<{ category: string }>) {
  return (
    <MetaCard>
      <Tag01Icon width={24} height={24} className="text-ink-muted" />
      <div>
        <div className="text-xs text-ink-faint">Category</div>
        <div className="text-sm text-ink-body">
          {getCategoryLabel(category)}
        </div>
      </div>
    </MetaCard>
  );
}

function NativeCreatorCard() {
  return (
    <MetaCard>
      <div>
        <div className="text-xs text-ink-faint">Created by</div>
        <div className="flex items-center gap-1.5">
          <GaiaWordmark width={62} height={18} />
          <CheckmarkBadge01Icon
            width={15}
            height={15}
            className="shrink-0 text-accent"
          />
        </div>
      </div>
    </MetaCard>
  );
}

function CommunityCreatorCard({
  creator,
}: Readonly<{
  creator: PublicIntegrationResponse["creator"];
}>) {
  return (
    <MetaCard>
      {creator?.picture ? (
        <Avatar size="sm" className="h-6 w-6">
          <Avatar.Image
            src={creator.picture || undefined}
            alt={creator.name || "Creator"}
            width={24}
            height={24}
            loading="eager"
          />
          <Avatar.Fallback>{creator.name?.charAt(0) ?? "?"}</Avatar.Fallback>
        </Avatar>
      ) : (
        <UserCircle02Icon width={24} height={24} className="text-ink-muted" />
      )}
      <div>
        <div className="text-xs text-ink-faint">Created by</div>
        <div className="text-sm text-ink-body">
          {creator?.name || "Unknown"}
        </div>
      </div>
    </MetaCard>
  );
}

function UsersCard({
  cloneCount,
}: Readonly<Pick<PublicIntegrationResponse, "cloneCount">>) {
  return (
    <MetaCard>
      <GitForkIcon width={24} height={24} className="text-ink-muted" />
      <div>
        <div className="text-xs text-ink-faint">Users</div>
        <div className="text-sm text-ink-body">{cloneCount}</div>
      </div>
    </MetaCard>
  );
}

function AuthCard({
  authType,
}: Readonly<Pick<PublicIntegrationResponse, "authType">>) {
  return (
    <MetaCard>
      <Key01Icon width={24} height={24} className="text-ink-muted" />
      <div>
        <div className="text-xs text-ink-faint">Auth</div>
        <div className="text-sm text-ink-body">
          {authType === "oauth" || authType === "bearer"
            ? AUTH_TYPE_LABELS[authType]
            : "No Auth"}
        </div>
      </div>
    </MetaCard>
  );
}

function PublishedCard({
  publishedAt,
}: Readonly<Pick<PublicIntegrationResponse, "publishedAt">>) {
  return (
    <MetaCard>
      <DateTimeIcon width={24} height={24} className="text-ink-muted" />
      <div>
        <div className="text-xs text-ink-faint">Published</div>
        <div className="text-sm text-ink-body">
          {publishedAt
            ? formatDistanceToNow(new Date(publishedAt), { addSuffix: true })
            : "N/A"}
        </div>
      </div>
    </MetaCard>
  );
}

export function IntegrationMetaBar({
  integration,
  isNative,
}: Readonly<IntegrationMetaBarProps>) {
  return (
    <div className="flex flex-wrap items-start gap-4">
      <CategoryCard category={integration.category} />
      {isNative ? (
        // A company's own server is theirs, not GAIA's.
        integration.origin === "code" && <NativeCreatorCard />
      ) : (
        <CommunityCreatorCard creator={integration.creator} />
      )}
      {!isNative && <UsersCard cloneCount={integration.cloneCount} />}
      {isNative ? (
        <AuthCard authType={integration.authType} />
      ) : (
        <PublishedCard publishedAt={integration.publishedAt} />
      )}
    </div>
  );
}
