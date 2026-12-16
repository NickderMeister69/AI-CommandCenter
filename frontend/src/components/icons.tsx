// Schlichte Liniensymbole (24er-Raster, 1,75 px Strich), eigene Zeichnungen.
import type { ReactNode } from "react";

function Icon({ children, className = "h-[18px] w-[18px]" }: { children: ReactNode; className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden
    >
      {children}
    </svg>
  );
}

const icons = {
  dashboard: (
    <Icon>
      <rect x="3.5" y="3.5" width="7" height="8" rx="1.5" />
      <rect x="13.5" y="3.5" width="7" height="5" rx="1.5" />
      <rect x="13.5" y="11.5" width="7" height="9" rx="1.5" />
      <rect x="3.5" y="14.5" width="7" height="6" rx="1.5" />
    </Icon>
  ),
  monitor: (
    <Icon>
      <path d="M3 12h4l2.5-6 5 12 2.5-6h4" />
    </Icon>
  ),
  terminal: (
    <Icon>
      <rect x="3" y="4.5" width="18" height="15" rx="2" />
      <path d="m7 9.5 3 2.5-3 2.5M12.5 15H17" />
    </Icon>
  ),
  tasks: (
    <Icon>
      <path d="m4 7 2 2 3.5-4M4 16l2 2 3.5-4M13 8h7M13 17h7" />
    </Icon>
  ),
  agents: (
    <Icon>
      <rect x="5" y="7" width="14" height="11" rx="3" />
      <path d="M12 3.5V7M9.5 12h.01M14.5 12h.01M9.5 15.5h5" />
    </Icon>
  ),
  projects: (
    <Icon>
      <path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z" />
    </Icon>
  ),
  usage: (
    <Icon>
      <path d="M4 20V10M10 20V4M16 20v-7M21 20H3" />
    </Icon>
  ),
  benchmark: (
    <Icon>
      <path d="M4 16a8 8 0 1 1 16 0" />
      <path d="m12 16 4-5" />
      <path d="M3 20h18" />
    </Icon>
  ),
  routing: (
    <Icon>
      <circle cx="6" cy="12" r="2" />
      <circle cx="18" cy="6" r="2" />
      <circle cx="18" cy="18" r="2" />
      <path d="M8 12h3c2 0 3-6 5-6M11 12c2 0 3 6 5 6" />
    </Icon>
  ),
  network: (
    <Icon>
      <circle cx="12" cy="12" r="2.5" />
      <circle cx="5" cy="6" r="1.75" />
      <circle cx="19" cy="6" r="1.75" />
      <circle cx="5" cy="18" r="1.75" />
      <circle cx="19" cy="18" r="1.75" />
      <path d="m6.5 7.2 3.6 3.2M17.5 7.2l-3.6 3.2M6.5 16.8l3.6-3.2M17.5 16.8l-3.6-3.2" />
    </Icon>
  ),
  later: (
    <Icon>
      <circle cx="12" cy="12" r="8.5" />
      <path d="M12 7.5V12l3 2" />
    </Icon>
  ),
  chevron: (
    <Icon className="h-3.5 w-3.5">
      <path d="m9 6 6 6-6 6" />
    </Icon>
  ),
  launch: (
    <Icon className="h-4 w-4">
      <path d="M14 4h6v6M20 4l-9 9M18 14v4.5a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 4 18.5v-11A1.5 1.5 0 0 1 5.5 6H10" />
    </Icon>
  ),
};

export type IconName = keyof typeof icons;

export function AppIcon({ name }: { name: IconName }) {
  return icons[name];
}
