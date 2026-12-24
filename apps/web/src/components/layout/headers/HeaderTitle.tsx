import type { ReactNode } from "react";

interface HeaderTitleProps {
  icon: ReactNode;
  text: string;
}

export function HeaderTitle({ icon, text }: Readonly<HeaderTitleProps>) {
  return (
    <div className="flex items-center gap-2 pl-0 text-ink-faint">
      {icon}
      <span>{text}</span>
    </div>
  );
}
