import Link from "next/link";
import { cloneElement, isValidElement } from "react";
import { StatusBadge } from "@/components/navigation/StatusBadge";
import { ThemeSwitch } from "@/components/navigation/ThemeSwitch";
import { connect } from "@/config/appConfig";

/** Status, the company, the theme and where else to find us. */
export function FooterBar() {
  return (
    // Three columns rather than space-between, so the company stays in the middle of the footer.
    <div className="mx-auto mt-14 grid max-w-6xl items-center justify-items-center gap-5 text-[15px] text-ink sm:grid-cols-3">
      <StatusBadge />
      <Link
        href="https://twitter.com/madebyexp"
        target="_blank"
        rel="noopener noreferrer"
        className="transition-colors hover:text-ink-strong"
      >
        The Experience Company Inc.
      </Link>
      <div className="flex items-center gap-4 sm:justify-self-end">
        <ThemeSwitch />
        {connect.map(({ href, label, description, external, icon }) => (
          <Link
            key={href}
            href={href}
            target={external ? "_blank" : undefined}
            rel={external ? "noopener noreferrer" : undefined}
            title={description}
            aria-label={`${label}: ${description}`}
            className="-m-1.5 p-1.5 transition-colors hover:text-ink-strong"
          >
            {/* Without their own colours the icons read as one set; the link already carries the name. */}
            {isValidElement<{ color?: string; "aria-hidden"?: boolean }>(icon)
              ? cloneElement(icon, { color: undefined, "aria-hidden": true })
              : icon}
          </Link>
        ))}
      </div>
    </div>
  );
}
