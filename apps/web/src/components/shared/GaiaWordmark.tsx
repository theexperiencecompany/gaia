interface GaiaWordmarkProps {
  width: number;
  height: number;
  alt?: string;
}

/** The GAIA logo with its name, white on dark surfaces and ink on light ones; the browser fetches only the one it shows. */
export function GaiaWordmark({
  width,
  height,
  alt = "GAIA",
}: Readonly<GaiaWordmarkProps>) {
  return (
    <span
      role="img"
      aria-label={alt}
      className="gaia-wordmark"
      style={{ width, height }}
    />
  );
}
