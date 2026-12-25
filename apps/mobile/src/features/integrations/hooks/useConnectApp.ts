import { toast } from "sonner-native";
import { useIntegrations } from "./useIntegrations";

/** Connect an app from anywhere in GAIA, and say how it went. */
export function useConnectApp() {
  const { integrations, connectIntegration } = useIntegrations();
  return async ({ id, name }: { id: string; name?: string }) => {
    const label =
      name ?? integrations.find((item) => item.id === id)?.name ?? "that app";
    try {
      const { status } = await connectIntegration(id);
      if (status === "connected") toast.success(`Connected to ${label}`);
      else if (status === "error") toast.error(`Couldn't connect ${label}`);
    } catch (error) {
      toast.error(
        `Couldn't connect ${label}`,
        error instanceof Error ? { description: error.message } : undefined,
      );
    }
  };
}
