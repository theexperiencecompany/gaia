import { type IconProps, Path, Svg } from "@card-kit/svg";

const LINE_ICON = {
  width: "24",
  height: "24",
  viewBox: "0 0 24 24",
  fill: "none",
  stroke: "currentColor",
  strokeWidth: "2",
  strokeLinecap: "round",
  strokeLinejoin: "round",
} as const;

/** Marks the icon set has no equal for, drawn once for the web and the phone. */

export function Gmail(props: Readonly<IconProps>) {
  return (
    <Svg
      fill="transparent"
      height="100"
      viewBox="0 0 256 193"
      width="100"
      {...props}
    >
      <Path
        d="M58.182 192.05V93.14L27.507 65.077L0 49.504v125.091c0 9.658 7.825 17.455 17.455 17.455z"
        fill="#4285f4"
      />
      <Path
        d="M197.818 192.05h40.727c9.659 0 17.455-7.826 17.455-17.455V49.505l-31.156 17.837l-27.026 25.798z"
        fill="#34a853"
      />
      <Path
        d="m58.182 93.14l-4.174-38.647l4.174-36.989L128 69.868l69.818-52.364l4.669 34.992l-4.669 40.644L128 145.504z"
        fill="#ea4335"
      />
      <Path
        d="M197.818 17.504V93.14L256 49.504V26.231c0-21.585-24.64-33.89-41.89-20.945z"
        fill="#fbbc04"
      />
      <Path
        d="m0 49.504l26.759 20.07L58.182 93.14V17.504L41.89 5.286C24.61-7.66 0 4.646 0 26.23z"
        fill="#c5221f"
      />
    </Svg>
  );
}

export function GoogleCalendarIcon(props: Readonly<IconProps>) {
  return (
    <Svg height="100" viewBox="0 0 256 256" width="100" {...props}>
      <Path d="M195.368 60.632H60.632v134.736h134.736z" fill="#fff" />
      <Path
        d="M195.368 256L256 195.368l-30.316-5.172l-30.316 5.172l-5.533 27.73z"
        fill="#ea4335"
      />
      <Path
        d="M0 195.368v40.421C0 246.956 9.044 256 20.21 256h40.422l6.225-30.316l-6.225-30.316l-33.033-5.172z"
        fill="#188038"
      />
      <Path
        d="M256 60.632V20.21C256 9.044 246.956 0 235.79 0h-40.422q-5.532 22.554-5.533 33.196q0 10.641 5.533 27.436q20.115 5.76 30.316 5.76T256 60.631"
        fill="#1967d2"
      />
      <Path d="M256 60.632h-60.632v134.736H256z" fill="#fbbc04" />
      <Path d="M195.368 195.368H60.632V256h134.736z" fill="#34a853" />
      <Path
        d="M195.368 0H20.211C9.044 0 0 9.044 0 20.21v175.158h60.632V60.632h134.736z"
        fill="#4285f4"
      />
      <Path
        d="M88.27 165.154c-5.036-3.402-8.523-8.37-10.426-14.94l11.689-4.816q1.59 6.063 5.558 9.398c2.627 2.223 5.827 3.318 9.566 3.318q5.734 0 9.852-3.487c2.746-2.324 4.127-5.288 4.127-8.875q0-5.508-4.345-8.994c-2.897-2.324-6.535-3.486-10.88-3.486h-6.754v-11.57h6.063q5.608 0 9.448-3.033c2.56-2.02 3.84-4.783 3.84-8.303c0-3.132-1.145-5.625-3.435-7.494c-2.29-1.87-5.188-2.813-8.708-2.813c-3.436 0-6.164.91-8.185 2.745a16.1 16.1 0 0 0-4.413 6.754l-11.57-4.817c1.532-4.345 4.345-8.185 8.471-11.503s9.398-4.985 15.798-4.985c4.733 0 8.994.91 12.767 2.745c3.772 1.836 6.736 4.379 8.875 7.613c2.14 3.25 3.2 6.888 3.2 10.93c0 4.126-.993 7.613-2.98 10.476s-4.43 5.052-7.327 6.585v.69a22.25 22.25 0 0 1 9.398 7.327c2.442 3.284 3.672 7.208 3.672 11.79c0 4.58-1.163 8.673-3.487 12.26c-2.324 3.588-5.54 6.417-9.617 8.472c-4.092 2.055-8.69 3.1-13.793 3.1c-5.912.016-11.369-1.685-16.405-5.087m71.797-58.005l-12.833 9.28l-6.417-9.734l23.023-16.607h8.825v78.333h-12.598z"
        fill="#4285f4"
      />
    </Svg>
  );
}

export function TwitterIcon(props: Readonly<IconProps>) {
  return (
    <Svg
      width="16"
      height="16"
      fill="currentColor"
      viewBox="0 0 16 16"
      {...props}
    >
      <Path d="M5.026 15c6.038 0 9.341-5.003 9.341-9.334q.002-.211-.006-.422A6.7 6.7 0 0 0 16 3.542a6.7 6.7 0 0 1-1.889.518 3.3 3.3 0 0 0 1.447-1.817 6.5 6.5 0 0 1-2.087.793A3.286 3.286 0 0 0 7.875 6.03a9.32 9.32 0 0 1-6.767-3.429 3.29 3.29 0 0 0 1.018 4.382A3.3 3.3 0 0 1 .64 6.575v.045a3.29 3.29 0 0 0 2.632 3.218 3.2 3.2 0 0 1-.865.115 3 3 0 0 1-.614-.057 3.28 3.28 0 0 0 3.067 2.277A6.6 6.6 0 0 1 .78 13.58a6 6 0 0 1-.78-.045A9.34 9.34 0 0 0 5.026 15" />
    </Svg>
  );
}

export function CloudFogIcon(props: Readonly<IconProps>) {
  return (
    <Svg
      viewBox="0 0 24 24"
      width={24}
      height={24}
      color={"currentColor"}
      fill={"none"}
      {...props}
    >
      <Path
        d="M17.48 9C17.49 9 17.49 9 17.5 9C19.99 9 22 11.01 22 13.5C22 15.99 19.99 18 17.5 18H7C4.24 18 2 15.76 2 13C2 10.4 3.98 8.26 6.52 8.02M17.48 9C17.49 8.84 17.5 8.67 17.5 8.5C17.5 5.46 15.04 3 12 3C9.12 3 6.76 5.21 6.52 8.02M17.48 9C17.38 10.13 16.93 11.17 16.24 12M6.52 8.02C6.68 8.01 6.84 8 7 8C8.13 8 9.16 8.37 10 9"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <Path
        d="M6 21H8"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <Path
        d="M11 21H13"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
      <Path
        d="M16 21H18"
        stroke="currentColor"
        strokeWidth="1.5"
        strokeLinecap="round"
      />
    </Svg>
  );
}

export function RedditIcon(props: Readonly<IconProps>) {
  return (
    <Svg viewBox="0 0 24 24" fill="currentColor" {...props}>
      <Path d="M12 0A12 12 0 0 0 0 12a12 12 0 0 0 12 12 12 12 0 0 0 12-12A12 12 0 0 0 12 0zm5.01 4.744c.688 0 1.25.561 1.25 1.249a1.25 1.25 0 0 1-2.498.056l-2.597-.547-.8 3.747c1.824.07 3.48.632 4.674 1.488.308-.309.73-.491 1.207-.491.968 0 1.754.786 1.754 1.754 0 .716-.435 1.333-1.01 1.614a3.111 3.111 0 0 1 .042.52c0 2.694-3.13 4.87-7.004 4.87-3.874 0-7.004-2.176-7.004-4.87 0-.183.015-.366.043-.534A1.748 1.748 0 0 1 4.028 12c0-.968.786-1.754 1.754-1.754.463 0 .898.196 1.207.49 1.207-.883 2.878-1.43 4.744-1.487l.885-4.182a.342.342 0 0 1 .14-.197.35.35 0 0 1 .238-.042l2.906.617a1.214 1.214 0 0 1 1.108-.701zM9.25 12C8.561 12 8 12.562 8 13.25c0 .687.561 1.248 1.25 1.248.687 0 1.248-.561 1.248-1.249 0-.688-.561-1.249-1.249-1.249zm5.5 0c-.687 0-1.248.561-1.248 1.25 0 .687.561 1.248 1.249 1.248.688 0 1.249-.561 1.249-1.249 0-.687-.562-1.249-1.25-1.249zm-5.466 3.99a.327.327 0 0 0-.231.094.33.33 0 0 0 0 .463c.842.842 2.484.913 2.961.913.477 0 2.105-.056 2.961-.913a.361.361 0 0 0 .029-.463.33.33 0 0 0-.464 0c-.547.533-1.684.73-2.512.73-.828 0-1.979-.196-2.512-.73a.326.326 0 0 0-.232-.095z" />
    </Svg>
  );
}

export function ChevronLeft(props: Readonly<IconProps>) {
  return (
    <Svg {...LINE_ICON} {...props}>
      <Path d="m15 18-6-6 6-6" />
    </Svg>
  );
}

export function ChevronRight(props: Readonly<IconProps>) {
  return (
    <Svg {...LINE_ICON} {...props}>
      <Path d="m9 18 6-6-6-6" />
    </Svg>
  );
}

export function ShieldAlertIcon(props: Readonly<IconProps>) {
  return (
    <Svg
      width="24"
      height="24"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      {...props}
    >
      <Path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z" />
      <Path d="M12 8v4" />
      <Path d="M12 16h.01" />
    </Svg>
  );
}

export function ChevronDown(props: Readonly<IconProps>) {
  return (
    <Svg {...LINE_ICON} {...props}>
      <Path d="m6 9 6 6 6-6" />
    </Svg>
  );
}

export function ChevronUp(props: Readonly<IconProps>) {
  return (
    <Svg {...LINE_ICON} {...props}>
      <Path d="m18 15-6-6-6 6" />
    </Svg>
  );
}

export function BrainIcon(props: Readonly<IconProps>) {
  return (
    <Svg {...LINE_ICON} {...props}>
      <Path d="M12 18V5" />
      <Path d="M15 13a4.17 4.17 0 0 1-3-4 4.17 4.17 0 0 1-3 4" />
      <Path d="M17.598 6.5A3 3 0 1 0 12 5a3 3 0 1 0-5.598 1.5" />
      <Path d="M17.997 5.125a4 4 0 0 1 2.526 5.77" />
      <Path d="M18 18a4 4 0 0 0 2-7.464" />
      <Path d="M19.967 17.483A4 4 0 1 1 12 18a4 4 0 1 1-7.967-.517" />
      <Path d="M6 18a4 4 0 0 1-2-7.464" />
      <Path d="M6.003 5.125a4 4 0 0 0-2.526 5.77" />
    </Svg>
  );
}

/** Reddit's orange, for its icon in a card header; a native svg cannot read a CSS variable. */
export const REDDIT_ORANGE = "#FF4500";
