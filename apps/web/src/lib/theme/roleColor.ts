/**
 * A colour role as the hex on screen now, for a canvas, which cannot read CSS variables.
 * Read it again when useTheme changes.
 */
export function roleColor(role: string): string {
  const probe = document.createElement("span");
  probe.style.color = `var(--color-${role})`;
  document.body.append(probe);
  const channels = getComputedStyle(probe).color.match(/[\d.]+/g);
  probe.remove();
  if (!channels || channels.length < 3)
    throw new Error(`not a colour role: ${role}`);
  return `#${channels
    .slice(0, 3)
    .map((channel) => Number(channel).toString(16).padStart(2, "0"))
    .join("")}`;
}
