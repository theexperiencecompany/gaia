"use client";

import { useCallback, useState } from "react";
import { GaiaWordmark } from "@/components/shared/GaiaWordmark";
import { LinkButton } from "@/components/shared/LinkButton";
import { clientLazy } from "@/lib/clientLazy";

// Right-click brand menu loads only when a user actually context-clicks the
// logo, keeping menu actions, icons, and canvas export code off every page.
const LogoContextMenuPopover = clientLazy(
  () => import("./LogoContextMenuPopover"),
);

interface LogoWithContextMenuProps {
  className?: string;
  width?: number;
  height?: number;
}

export function LogoWithContextMenu({
  className = "px-2",
  width = 100,
  height = 30,
}: Readonly<LogoWithContextMenuProps>) {
  const [menuPos, setMenuPos] = useState<{ x: number; y: number } | null>(null);

  const handleContextMenu = useCallback(
    (event: React.MouseEvent<HTMLElement>) => {
      event.preventDefault();
      setMenuPos({ x: event.clientX, y: event.clientY });
    },
    [],
  );

  const handleClose = useCallback(() => setMenuPos(null), []);

  return (
    <>
      <LinkButton
        href="/"
        aria-label="GAIA home"
        variant="ghost"
        className={className}
        onContextMenu={handleContextMenu}
      >
        <div className="transition-transform duration-200 hover:scale-102">
          <GaiaWordmark alt="GAIA Logo" width={width} height={height} />
        </div>
      </LinkButton>
      {menuPos && (
        <LogoContextMenuPopover
          x={menuPos.x}
          y={menuPos.y}
          onClose={handleClose}
        />
      )}
    </>
  );
}
