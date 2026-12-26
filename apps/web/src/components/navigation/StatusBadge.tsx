/**
 * The status page's own badge. Its dark version, whose black box `screen` leaves out, so
 * only the words show on the footer's glass. A cross-origin frame: `ph-no-capture` stops
 * PostHog from reaching into it, which throws a SecurityError, and the badge is static
 * HTML with one target="_blank" link, so popups are the only capability it gets.
 */
export function StatusBadge() {
  return (
    <iframe
      src="https://status.heygaia.io/badge?theme=dark"
      title="GAIA API Status"
      className="ph-no-capture mix-blend-screen scheme-normal sm:justify-self-start"
      scrolling="no"
      height={30}
      width={186}
      sandbox="allow-popups"
    />
  );
}
