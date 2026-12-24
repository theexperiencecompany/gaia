import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

interface ConsentNoticeProps {
  icon: ReactNode;
  title: string;
  line: string;
}

export function ConsentNotice({
  icon,
  title,
  line,
}: Readonly<ConsentNoticeProps>) {
  return (
    <div
      className={surfaceVariants({
        size: "lg",
        className: "flex flex-col items-center gap-3 text-center",
      })}
    >
      {icon}
      <h2 className="text-lg font-medium">{title}</h2>
      <p className="text-pretty text-sm text-ink-muted">{line}</p>
    </div>
  );
}
