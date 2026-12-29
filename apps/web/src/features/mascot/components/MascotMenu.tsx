"use client";

import {
  createContext,
  type MouseEvent,
  type ReactNode,
  useCallback,
  useContext,
  useState,
} from "react";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { preloadCustomiser } from "@/features/mascot/lib/customiserCode";
import { clientLazy } from "@/lib/clientLazy";

const MascotModal = clientLazy(() =>
  import("@/features/mascot/components/MascotModal").then((m) => ({
    default: m.MascotModal,
  })),
);

const MascotMenuPopover = clientLazy(() => import("./MascotMenuPopover"));

const CustomiseContext = createContext<(() => void) | null>(null);

/** Lets every GAIA inside be customised from its menu, in one pop-up. */
export function MascotMenuProvider({
  children,
}: Readonly<{ children: ReactNode }>) {
  const [isOpen, setIsOpen] = useState(false);
  const [hasOpened, setHasOpened] = useState(false);
  const [open] = useState(() => () => {
    setHasOpened(true);
    setIsOpen(true);
  });
  return (
    <CustomiseContext.Provider value={open}>
      {children}
      {hasOpened && (
        <MascotModal isOpen={isOpen} onClose={() => setIsOpen(false)} />
      )}
    </CustomiseContext.Provider>
  );
}

const GAP_PX = 8;
/** Wider than this there is room beside it; a small one stands next to its words. */
const LARGE_PX = 80;

interface MascotMenuProps {
  /** Something it has with it that can be put away. */
  held?:
    | { label: string; isHeld: boolean; onChange: (isHeld: boolean) => void }
    | undefined;
  children: ReactNode;
}

/** A right click on the user's GAIA, or holding it on a touch screen, offers to customise it. */
export function MascotMenu({ held, children }: Readonly<MascotMenuProps>) {
  const customise = useContext(CustomiseContext);
  const { name } = useMascot();
  const [menuPosition, setMenuPosition] = useState<{
    x: number;
    y: number;
  } | null>(null);

  const handleContextMenu = useCallback((event: MouseEvent<HTMLElement>) => {
    event.preventDefault();
    event.stopPropagation();
    preloadCustomiser();
    const { left, right, top, bottom, width, height } =
      event.currentTarget.getBoundingClientRect();
    const isLarge = width > LARGE_PX;
    setMenuPosition({
      x: isLarge ? right + GAP_PX : left,
      y: isLarge ? top + height / 3 : bottom + GAP_PX,
    });
  }, []);

  const closeMenu = useCallback(() => setMenuPosition(null), []);

  if (!customise) return children;
  return (
    <>
      <div className="size-fit" onContextMenu={handleContextMenu}>
        {children}
      </div>
      {menuPosition && (
        <MascotMenuPopover
          x={menuPosition.x}
          y={menuPosition.y}
          name={name}
          onCustomise={customise}
          held={held}
          onClose={closeMenu}
        />
      )}
    </>
  );
}
