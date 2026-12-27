"use client";

import { Cancel01Icon, Download02Icon } from "@icons";
import type { ReactNode } from "react";
import { usePanelDrawsClose } from "@/components/layout/sidebar/RightSidebarSlot";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { LinkButton } from "@/components/shared/LinkButton";
import { artifactPdfDownloadUrl } from "@/features/artifacts/api/artifactsApi";
import { useArtifact } from "@/features/artifacts/hooks/useArtifact";
import { LazyArtifactRenderer } from "@/features/artifacts/LazyArtifactRenderer";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";
import { ShareLinkControls } from "@/features/short-links/components/ShareLinkControls";
import { useCloseRightSidebar } from "@/stores/layoutStore";

interface ArtifactViewerProps {
  artifactId: string;
  title: string;
}

/** The frame an artifact opens in: its title, what can be done with it, and the way out. */
export function ArtifactFrame({
  title,
  actions,
  children,
}: Readonly<{ title: string; actions?: ReactNode; children: ReactNode }>) {
  const closeSidebar = useCloseRightSidebar();
  const drawsClose = usePanelDrawsClose();
  return (
    <div className="flex h-full min-h-0 flex-col bg-inset">
      <div className="flex min-h-12 shrink-0 items-center gap-2 bg-raised px-3">
        <p title={title} className="min-w-0 flex-1 truncate text-sm text-ink">
          {title}
        </p>
        {actions}
        {drawsClose && (
          <GaiaButton
            isIconOnly
            size="sm"
            variant="ghost"
            onPress={closeSidebar}
            aria-label="Close artifact"
          >
            <Cancel01Icon size={16} />
          </GaiaButton>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
        {children}
      </div>
    </div>
  );
}

/** A stored artifact in the right-sidebar viewer. */
export function ArtifactViewer({
  artifactId,
  title,
}: Readonly<ArtifactViewerProps>) {
  const { data, isPending, error } = useArtifact(artifactId);

  let artifactBody: ReactNode;
  if (isPending) {
    artifactBody = (
      <div className="flex justify-center p-10">
        <MascotSpinner size="inline" />
      </div>
    );
  } else if (error) {
    artifactBody = <p className="p-6 text-sm text-danger">{error.message}</p>;
  } else {
    artifactBody = <LazyArtifactRenderer program={data.program} />;
  }

  return (
    <ArtifactFrame
      title={title}
      actions={
        <>
          <LinkButton
            isIconOnly
            size="sm"
            variant="ghost"
            href={artifactPdfDownloadUrl(artifactId)}
            download
            aria-label="Download PDF"
          >
            <Download02Icon size={16} />
          </LinkButton>
          <ShareLinkControls
            iconOnly
            target={{ type: "openui_artifact", id: artifactId }}
          />
        </>
      }
    >
      {artifactBody}
    </ArtifactFrame>
  );
}
