import "@shared/sign-in/style.css";
import Image from "next/image";
import type { ReactNode, Ref } from "react";

/** GAIA on its card with nothing moving yet, and whatever is written on it. */
export function StillCard({
  ref,
  children,
}: Readonly<{ ref?: Ref<HTMLDivElement>; children?: ReactNode }>) {
  return (
    <div ref={ref} className="gaia-sign-in has-still">
      <div className="still" aria-hidden="true">
        <div className="glass" />
        <Image
          className="face"
          src="/brand/gaia_face.webp"
          alt=""
          width={172}
          height={172}
          priority
        />
      </div>
      <div className="words">{children}</div>
    </div>
  );
}
