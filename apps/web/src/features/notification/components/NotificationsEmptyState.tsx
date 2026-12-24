import { NotificationIcon } from "@icons";

interface NotificationsEmptyStateProps {
  title: string;
  description: string;
}

export const NotificationsEmptyState = ({
  title,
  description,
}: NotificationsEmptyStateProps) => {
  return (
    <div className="flex flex-col items-center gap-3 text-center">
      <div className="flex size-12 items-center justify-center rounded-full bg-panel">
        <NotificationIcon className="size-5 text-ink-faint" />
      </div>
      <div>
        <p className="text-sm font-medium text-ink">{title}</p>
        <p className="mt-0.5 text-xs text-ink-faint">{description}</p>
      </div>
    </div>
  );
};
