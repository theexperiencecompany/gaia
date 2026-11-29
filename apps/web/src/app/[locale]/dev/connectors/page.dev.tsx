"use client";

import { Spinner } from "@heroui/react";
import type { JSX } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";

import { ApprovalSection } from "./ApprovalSection";
import { ChatCardSection } from "./ChatCardSection";
import { CliLoginSection } from "./CliLoginSection";
import { IntegrationRowsSection } from "./IntegrationRowsSection";
import { KeyInfoSection } from "./KeyInfoSection";
import { ModalsSection } from "./ModalsSection";
import { SidebarSection } from "./SidebarSection";
import { ToolRunSection } from "./ToolRunSection";
import { useGalleryTransport } from "./useGalleryTransport";

export default function ConnectorGalleryPage(): JSX.Element {
  const transportReady = useGalleryTransport();
  const ownerId = useCurrentUser()?.user_id ?? null;

  return (
    <div className="h-screen overflow-y-auto bg-primary-bg text-zinc-100">
      <div className="mx-auto max-w-7xl divide-y divide-zinc-800 px-8 py-8">
        <header className="pb-6">
          <h1 className="text-2xl font-semibold">Connector surfaces</h1>
          <p className="mt-2 text-sm text-zinc-400">
            Every connector UI in each state, rendered by the real components.
            API calls are answered from fixtures; drafted connectors belong to
            the signed-in user.
          </p>
        </header>
        {transportReady ? (
          <>
            <ChatCardSection ownerId={ownerId} />
            <CliLoginSection />
            <ToolRunSection />
            <KeyInfoSection />
            <ApprovalSection />
            <IntegrationRowsSection ownerId={ownerId} />
            <SidebarSection ownerId={ownerId} />
            <ModalsSection />
          </>
        ) : (
          <Spinner className="mt-8" />
        )}
      </div>
    </div>
  );
}
