import type { ReactNode } from "react";

interface LinkPageCardProps {
  children: ReactNode;
}

/** The card itself, also drawn on its own by the dev gallery. */
export function LinkPagePanel({ children }: LinkPageCardProps) {
  return (
    <div className="w-full max-w-md rounded-3xl bg-zinc-900 p-8 text-center">
      {children}
    </div>
  );
}

/** The centred card a page opened from a chat-app link sits in: connect links and secret requests. */
export function LinkPageCard({ children }: LinkPageCardProps) {
  return (
    <div className="flex min-h-screen items-center justify-center bg-black p-4">
      <LinkPagePanel>{children}</LinkPagePanel>
    </div>
  );
}
