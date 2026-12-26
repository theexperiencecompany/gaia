import { surfaceVariants } from "@shared/cards/surface";
/** Shared card shell: rounded, flat, no outline, no shadow — matches GAIA surfaces. */
export function LinkCard({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <div className="flex h-full items-center justify-center p-4">
      <div
        className={surfaceVariants({
          tone: "panel",
          size: "lg",
          className: "w-full max-w-md text-center",
        })}
      >
        {children}
      </div>
    </div>
  );
}
