import type { ReactNode } from "react";

interface LinkPagePanelProps {
  children: ReactNode;
}

/** The card a chat-app link's page draws, also shown on its own by the dev gallery. */
export function LinkPagePanel({ children }: LinkPagePanelProps) {
  return (
    <div className="w-full max-w-md rounded-3xl bg-zinc-900 p-8 text-center">
      {children}
    </div>
  );
}
