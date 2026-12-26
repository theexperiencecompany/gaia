import { Alert02Icon, CheckmarkBadge01Icon } from "@icons";
import type { ConnectedAppIdentity } from "@shared/api/generated";
import { AppLogo } from "./AppLogo";

interface AppIdentityHeaderProps {
  app: ConnectedAppIdentity;
}

export function AppIdentityHeader({ app }: Readonly<AppIdentityHeaderProps>) {
  return (
    <header className="flex gap-3.5 pb-5">
      <AppLogo name={app.name} logoUri={app.logo_uri} />
      <div className="flex flex-col gap-1 pt-0.5">
        <h2 className="text-lg font-medium leading-tight">
          {app.name} wants to connect to your GAIA
        </h2>
        {app.verified ? (
          <p className="flex items-center gap-1 text-sm text-ink-muted">
            <CheckmarkBadge01Icon className="size-4 text-success" />
            Verified by {app.identity_host}
          </p>
        ) : (
          <p className="flex items-center gap-1 text-sm text-ink-muted">
            <Alert02Icon className="size-4 text-warning" />
            Not verified. Only allow it if you trust {app.identity_host}.
          </p>
        )}
        <p className="text-sm text-ink-faint">
          You&apos;ll go back to {app.redirect_host} when you&apos;re done.
        </p>
      </div>
    </header>
  );
}
