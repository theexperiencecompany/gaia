import Image from "next/image";

interface AppTileProps {
  src: string;
  size: number;
}

/** An app's logo on a white tile, as it would sit on a home screen. */
export function AppTile({ src, size }: Readonly<AppTileProps>) {
  const logo = Math.round(size * 0.6);
  return (
    <span
      className="flex items-center justify-center bg-sheet shadow-object"
      style={{ width: size, height: size, borderRadius: size * 0.24 }}
    >
      <Image
        src={src}
        alt=""
        width={logo * 2}
        height={logo * 2}
        draggable={false}
        className="object-contain"
        style={{ width: logo, height: logo }}
      />
    </span>
  );
}
