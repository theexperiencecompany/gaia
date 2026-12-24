import "./desktop-login.css";
import Image from "next/image";
import type { ReactNode } from "react";

interface DesktopLoginCardProps {
  title: string;
  line: string;
  /** A quiet way out, under the card. */
  footer?: ReactNode;
  children?: ReactNode;
}

/** GAIA sitting on a card of blue glass: the desktop app's own sign-in, held still. */
export function DesktopLoginCard({
  title,
  line,
  footer,
  children,
}: Readonly<DesktopLoginCardProps>) {
  return (
    <div className="on-media desktop-login-room flex min-h-screen w-full flex-col items-center justify-center px-6 pt-6">
      <Image
        src="/brand/gaia_face.webp"
        alt=""
        width={172}
        height={172}
        priority
        className="relative z-10 -mb-5"
      />
      <main className="desktop-login-card flex min-h-100 w-full max-w-160 flex-col items-center rounded-4xl px-8 pt-13 pb-8 text-center">
        <h1 className="font-serif text-4xl font-semibold text-on-dark">
          {title}
        </h1>
        <p className="mt-3 text-lg text-on-dark">{line}</p>
        <div className="mt-6 flex w-full max-w-80 flex-col items-center gap-2.5">
          {children}
        </div>
      </main>
      <div className="flex h-14 items-center">{footer}</div>
    </div>
  );
}
