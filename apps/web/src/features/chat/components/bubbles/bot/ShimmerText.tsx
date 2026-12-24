export function ShimmerText({ text }: Readonly<{ text: string }>) {
  return <span className="text-shimmer">{text}</span>;
}
