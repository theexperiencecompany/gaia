import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

interface ConsentNoticeProps {
  icon: ReactNode;
  title: string;
  body: string;
}

export function ConsentNotice({
  icon,
  title,
  body,
}: Readonly<ConsentNoticeProps>) {
  return (
    <div
      className={surfaceVariants({
        size: "lg",
        className: "flex flex-col items-center gap-3 text-center",
      })}
    >
      {icon}
      <h2 className="text-lg font-semibold">{title}</h2>
      <p className="text-pretty text-sm text-ink-muted">{body}</p>
    </div>
  );
}
