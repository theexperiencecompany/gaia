import { getCompleteTimeBasedGreeting } from "@shared/utils";
import { useMemo } from "react";
import { useCurrentUser } from "@/features/auth/hooks/useCurrentUser";
import { GreetingMascot } from "@/features/mascot/components/GreetingMascot";

export default function StarterText() {
  const user = useCurrentUser();

  const greeting = useMemo(() => {
    return getCompleteTimeBasedGreeting(user?.name ?? undefined);
  }, [user?.name]);

  return (
    <div className="flex items-center justify-center gap-4 font-medium">
      <GreetingMascot />
      <span
        suppressHydrationWarning
        className="text-4xl transition-opacity duration-300"
      >
        {greeting}
      </span>
    </div>
  );
}
