import { surfaceVariants } from "@shared/cards/surface";
import type { ReactNode } from "react";

interface MetaInfoCardProps {
  icon: ReactNode;
  label: string;
  value: string | ReactNode;
}

export default function MetaInfoCard({
  icon,
  label,
  value,
}: Readonly<MetaInfoCardProps>) {
  return (
    <div
      className={surfaceVariants({
        tone: "panel",
        pad: "none",
        className: "rounded-[2rem] flex items-center gap-2.5 px-4 py-2",
      })}
    >
      {icon}
      <div className="flex flex-col">
        <span className="text-xs text-ink-faint">{label}</span>
        <span className="text-sm font-medium text-foreground">{value}</span>
      </div>
    </div>
  );
}
