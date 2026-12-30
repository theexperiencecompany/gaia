export interface BlurLayer {
  blur: number;
  maskStops: [number, number, number, number]; // [fadeInStart, solidStart, solidEnd, fadeOutEnd]
  zIndex: number;
}

// Two progressive layers approximate the feathered blur edge at 1/4th the GPU
// framebuffer readback cost of the previous 8-pass (0.5..64px) stack.
const DEFAULT_BLUR_CONFIG: BlurLayer[] = [
  { blur: 4, maskStops: [0, 35, 65, 100], zIndex: 1 },
  { blur: 12, maskStops: [45, 75, 100, 100], zIndex: 2 },
];

export default function BlurStack({
  className,
  config = DEFAULT_BLUR_CONFIG,
}: Readonly<{
  className?: string;
  config?: BlurLayer[];
}>) {
  return (
    <div className={className}>
      <div style={{ position: "absolute", inset: 0, overflow: "hidden" }}>
        {config.map((layer, index) => {
          const [start, solidStart, solidEnd, end] = layer.maskStops;
          const maskImage = `linear-gradient(rgba(0,0,0,0) ${start}%, rgb(0,0,0) ${solidStart}%, rgb(0,0,0) ${solidEnd}%, rgba(0,0,0,0) ${end}%)`;

          return (
            <div
              // biome-ignore lint/suspicious/noArrayIndexKey: static stack
              key={index}
              style={{
                opacity: 1,
                position: "absolute",
                inset: 0,
                zIndex: layer.zIndex,
                maskImage,
                borderRadius: 0,
                pointerEvents: "none",
                backdropFilter: `blur(${layer.blur}px)`,
                WebkitBackdropFilter: `blur(${layer.blur}px)`,
              }}
            />
          );
        })}
      </div>
    </div>
  );
}
