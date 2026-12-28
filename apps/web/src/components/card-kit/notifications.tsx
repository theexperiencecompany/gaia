import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { useConfirmation } from "@/hooks/useConfirmation";

export { openUrl } from "@/lib/open-url";
export { NotificationsAPI as notificationsApi } from "@/services/api/notifications";

interface ConfirmRequest {
  title: string;
  message: string;
  confirmText: string;
  isDestructive: boolean;
}

/** Ask before going on; `dialog` is drawn by the card that asks. */
export function useConfirm() {
  const { confirm, confirmationProps } = useConfirmation();
  return {
    confirm: ({ isDestructive, ...request }: ConfirmRequest) =>
      confirm({
        ...request,
        variant: isDestructive ? "destructive" : "default",
      }),
    dialog: <ConfirmationDialog {...confirmationProps} />,
  };
}
