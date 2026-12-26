import { type ComponentProps, memo } from "react";
import { MascotSpinner } from "@/features/mascot/components/MascotSpinner";

// Lightweight CSS-only loader to reduce JS execution time
const SuspenseLoader = memo(function SuspenseLoader({
  fullHeight = false,
  fullWidth = false,
  size,
}: {
  fullHeight?: boolean;
  fullWidth?: boolean;
  size?: ComponentProps<typeof MascotSpinner>["size"];
}) {
  return (
    <div
      className={`w-full ${fullHeight ? "h-screen" : "h-full"} ${fullWidth ? "w-screen" : "w-full"} flex items-center justify-center p-3`}
    >
      <MascotSpinner size={size} />
    </div>
  );
});

export default SuspenseLoader;
