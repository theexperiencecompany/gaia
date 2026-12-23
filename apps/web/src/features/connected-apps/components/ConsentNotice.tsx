import type { ReactNode } from "react";

interface ConsentNoticeProps {
  icon: ReactNode;
  title: string;
  body: string;
}

export function ConsentNotice({ icon, title, body }: ConsentNoticeProps) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-2xl bg-card p-8 text-center">
      {icon}
      <h2 className="text-lg font-medium">{title}</h2>
      <p className="text-pretty text-sm text-ink-muted">{body}</p>
    </div>
  );
}
