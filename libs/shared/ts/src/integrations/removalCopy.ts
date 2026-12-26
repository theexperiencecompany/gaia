/** Title / message / confirm-label copy for a confirmation dialog. */
export interface DialogCopy {
  title: string;
  message: string;
  confirmText: string;
}

// Custom integrations are removed (permanently deleted if owned); native
// integrations are disconnected (revoke access) or removed if not yet
// connected. The confirm text doubles as the action button label.
export function getDisconnectDialogCopy(
  name: string,
  isCustom: boolean,
  isOwnIntegration: boolean,
  isConnected: boolean,
  noLongerPublished = false,
): DialogCopy {
  if (isCustom) {
    let message = `Remove ${name} from your workspace? You can add it again from the marketplace later.`;
    if (noLongerPublished)
      message = `Remove ${name} from your workspace? Its creator no longer publishes it, so you can't add it again.`;
    if (isOwnIntegration)
      message = `Remove ${name}? This permanently deletes the integration and its tools, and can't be undone.`;
    return { title: "Remove Integration", message, confirmText: "Remove" };
  }
  if (!isConnected) {
    return {
      title: "Remove Integration",
      message: `Remove ${name} from your workspace? You can add it again anytime.`,
      confirmText: "Remove",
    };
  }
  return {
    title: "Disconnect Integration",
    message: `Are you sure you want to disconnect ${name}? This will revoke access and you'll need to reconnect to use this integration again.`,
    confirmText: "Disconnect",
  };
}

/** What disconnecting one of an integration's accounts does. */
export const disconnectAccountMessage = (
  accountName: string,
  integrationName: string,
  isOnlyAccount: boolean,
): string =>
  isOnlyAccount
    ? `Disconnect ${accountName}? It is your only ${integrationName} account, so ${integrationName} will be disconnected.`
    : `Disconnect ${accountName}? GAIA will stop using this ${integrationName} account.`;
