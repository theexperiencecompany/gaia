"use client";

import {
  Description,
  InputGroup,
  Kbd,
  Label,
  Modal,
  TextArea,
  TextField,
} from "@heroui/react";
import { ConnectIcon, KeyIcon, PuzzleIcon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef } from "react";
import { fieldVariants } from "@/components/shared/fieldVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { useDeployment } from "@/features/settings/hooks/useSetupStatus";
import { useModalForm } from "@/hooks/ui/useModalForm";
import { useModalKeyboardSubmit } from "@/hooks/ui/useModalKeyboardSubmit";
import { usePlatform } from "@/hooks/ui/usePlatform";
import { getElectronAPI } from "@/lib/electron/api";
import { toast } from "@/lib/toast";
import { useComposerTextActions } from "@/stores/composerStore";
import { integrationsApi } from "../api/integrationsApi";
import { finishInBrowserMessage } from "../constants/connect";
import { useIntegrations } from "../hooks/useIntegrations";

const SERVER_URL_REGEX = /^https?:\/\/.+/;
const CONNECT_IN_CHAT_PROMPT = "Connect ";

interface MCPIntegrationModalProps {
  isOpen: boolean;
  onClose: () => void;
  onIntegrationCreated?: (integrationId: string) => void;
}

interface MCPFormData {
  name: string;
  description: string;
  server_url: string;
  bearer_token: string;
  requires_auth: boolean;
  auth_type: "none" | "oauth" | "bearer";
  is_public: boolean;
  [key: string]: unknown;
}

export const MCPIntegrationModal: React.FC<MCPIntegrationModalProps> = ({
  isOpen,
  onClose,
  onIntegrationCreated,
}) => {
  const { isMac, modifierKeyName } = usePlatform();
  const { createCustomIntegration } = useIntegrations();
  const allowsPrivateServers = useDeployment().private_network_endpoints;
  const router = useRouter();
  const { setPendingPrompt } = useComposerTextActions();

  // Use ref to always get latest callback (avoids stale closure in useModalForm)
  const onIntegrationCreatedRef = useRef(onIntegrationCreated);
  useEffect(() => {
    onIntegrationCreatedRef.current = onIntegrationCreated;
  });

  const initialData = useMemo<MCPFormData>(
    () => ({
      name: "",
      description: "",
      server_url: "",
      bearer_token: "",
      requires_auth: false,
      auth_type: "none",
      is_public: false,
    }),
    [],
  );

  const { formData, loading, handleSubmit, updateField, resetForm } =
    useModalForm<MCPFormData, string>({
      initialData,
      validate: [
        { field: "name", required: true, message: "Name is required" },
        {
          field: "server_url",
          required: true,
          custom: (value) => {
            if (!value || typeof value !== "string")
              return "Server URL is required";
            if (!SERVER_URL_REGEX.test(value)) {
              return "Please enter a valid URL starting with http:// or https://";
            }
            return null;
          },
        },
      ],
      onSubmit: async (data) => {
        const result = await createCustomIntegration({
          name: data.name,
          description: data.description?.trim() || undefined,
          server_url: data.server_url,
          requires_auth: !!data.bearer_token,
          auth_type: data.bearer_token ? "bearer" : "none",
          is_public: false,
          bearer_token: data.bearer_token || undefined,
        });

        // Handle auto-connection result
        const connection = result.connection;

        if (connection?.status === "connected") {
          toast.success(
            `Connected to ${result.name} with ${connection.toolsCount || 0} tools!`,
          );
        } else if (connection?.status === "requires_oauth") {
          if (getElectronAPI()) {
            await integrationsApi.connectIntegration(result.integrationId);
            toast.info(finishInBrowserMessage(result.name));
          } else if (connection.oauthUrl) {
            toast.info("Authorization required - redirecting...");
            window.location.href = connection.oauthUrl;
          }
        } else if (connection?.status === "failed") {
          toast.warning(
            `Integration created, but connection failed: ${connection.error || "Unknown error"}. You can retry from the integrations page.`,
          );
        } else {
          toast.success("Custom integration created successfully!");
        }

        // Return the integration ID to be passed to onSuccess
        return result.integrationId;
      },
      onSuccess: (integrationId?: string) => {
        handleClose();
        if (integrationId) {
          onIntegrationCreatedRef.current?.(integrationId);
        }
      },
      resetOnSuccess: true,
    });

  const handleClose = useCallback(() => {
    resetForm();
    onClose();
  }, [resetForm, onClose]);

  const connectInChat = useCallback(() => {
    setPendingPrompt(CONNECT_IN_CHAT_PROMPT);
    handleClose();
    router.push("/c");
  }, [setPendingPrompt, handleClose, router]);

  useModalKeyboardSubmit({ isOpen, loading, isMac, handleSubmit });

  return (
    <Modal
      isOpen={isOpen}
      onOpenChange={(nextOpen) => {
        if (!nextOpen && !loading) handleClose();
      }}
    >
      <Modal.Backdrop variant="blur" isDismissable={!loading}>
        <Modal.Container placement="center" size="lg">
          <Modal.Dialog className="shadow-none rounded-2xl">
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Header className="flex flex-col gap-1">
              <Modal.Heading className="text-xl font-semibold">
                New Integration
              </Modal.Heading>
              <p className="text-sm font-normal text-ink-muted">
                Connect a server that gives GAIA new tools
              </p>
            </Modal.Header>

            <Modal.Body>
              <div className="flex flex-col gap-4">
                <TextField
                  className={fieldVariants({ labelPlacement: "inside" })}
                  value={formData.name}
                  onChange={(value) => updateField("name", value)}
                  isRequired
                >
                  <Label>Name</Label>
                  <InputGroup>
                    <InputGroup.Prefix>
                      <PuzzleIcon width={16} height={16} />
                    </InputGroup.Prefix>
                    <InputGroup.Input
                      placeholder="Integration Name"
                      autoFocus
                    />
                  </InputGroup>
                </TextField>

                <TextField
                  className={fieldVariants({ labelPlacement: "inside" })}
                  value={formData.description || ""}
                  onChange={(value) => updateField("description", value)}
                >
                  <Label>Description</Label>
                  <TextArea
                    placeholder="What does this integration do?"
                    rows={2}
                  />
                </TextField>

                <TextField
                  className={fieldVariants({ labelPlacement: "inside" })}
                  value={formData.server_url}
                  onChange={(value) => updateField("server_url", value)}
                  isRequired
                >
                  <Label>Server URL</Label>
                  <InputGroup>
                    <InputGroup.Prefix>
                      <ConnectIcon width={16} height={16} />
                    </InputGroup.Prefix>
                    <InputGroup.Input placeholder="https://mcp.example.com/sse" />
                  </InputGroup>
                  <Description>
                    {allowsPrivateServers
                      ? "HTTP or SSE. A server on your network works too, and localhost is the machine GAIA runs on."
                      : "HTTP or SSE servers only."}
                  </Description>
                </TextField>

                <TextField
                  className={fieldVariants({ labelPlacement: "inside" })}
                  value={formData.bearer_token || ""}
                  onChange={(value) => updateField("bearer_token", value)}
                >
                  <Label>API key (optional)</Label>
                  <InputGroup>
                    <InputGroup.Prefix>
                      <KeyIcon width={16} height={16} />
                    </InputGroup.Prefix>
                    <InputGroup.Input
                      type="password"
                      placeholder="Paste the key the server gave you"
                    />
                  </InputGroup>
                  <Description>
                    Leave it empty to sign in with your account instead.
                  </Description>
                </TextField>

                <div
                  className={surfaceVariants({
                    tone: "panel",
                    size: "sm",
                    pad: "none",
                    className:
                      "flex items-center justify-between gap-3 py-2 pr-2 pl-3 text-xs text-ink-muted",
                  })}
                >
                  <span>Have a CLI, API or SDK instead?</span>
                  <GaiaButton
                    size="sm"
                    variant="default-soft"
                    onPress={connectInChat}
                    isDisabled={loading}
                  >
                    Connect it in chat
                  </GaiaButton>
                </div>
              </div>
            </Modal.Body>

            <Modal.Footer>
              <GaiaButton
                variant="ghost"
                onPress={handleClose}
                isDisabled={loading}
              >
                Cancel
              </GaiaButton>
              <GaiaButton
                onPress={handleSubmit}
                isPending={loading}
                variant="primary"
              >
                Create
                {!loading && (
                  <Kbd>
                    <Kbd.Abbr keyValue={modifierKeyName} />
                    <Kbd.Abbr keyValue="enter" />
                  </Kbd>
                )}
              </GaiaButton>
            </Modal.Footer>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
};
