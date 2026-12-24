import Image from "next/image";

/** GAIA's name at the top of a page a chat link opens, in the ink the visitor's theme can show. */
export function GaiaWordmark() {
  return (
    <>
      <Image
        src="/brand/gaia_wordmark_black.png"
        alt="GAIA"
        width={82}
        height={24}
        className="h-6 w-auto dark:hidden"
      />
      <Image
        src="/brand/gaia_wordmark_white.png"
        alt="GAIA"
        width={82}
        height={24}
        className="hidden h-6 w-auto dark:block"
      />
    </>
  );
}
