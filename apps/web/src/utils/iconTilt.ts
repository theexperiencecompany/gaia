/** The alternating tilt of an icon in an overlapping row; a lone icon stands straight. */
export function iconTilt(index: number, total: number): string {
  if (total <= 1) return "0deg";
  return index % 2 === 0 ? "8deg" : "-8deg";
}
