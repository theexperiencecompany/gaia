"use client";

import {
  createContext,
  type KeyboardEvent,
  type MouseEvent,
  type ReactNode,
  useCallback,
  useContext,
  useRef,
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
const ESTIMATED_MENU_WIDTH_PX = 192;
const ESTIMATED_MENU_HEIGHT_PX = 96;

function computeMenuPosition(rect: DOMRect): { x: number; y: number } {
  const viewportWidth = window.innerWidth;
  const viewportHeight = window.innerHeight;
  const isLarge = rect.width > LARGE_PX;

  let x = isLarge ? rect.right + GAP_PX : rect.left;
  if (x + ESTIMATED_MENU_WIDTH_PX > viewportWidth - GAP_PX) {
    x = isLarge
      ? rect.left - ESTIMATED_MENU_WIDTH_PX - GAP_PX
      : viewportWidth - ESTIMATED_MENU_WIDTH_PX - GAP_PX;
  }
  x = Math.max(GAP_PX, x);

  let y = isLarge ? rect.top + rect.height / 3 : rect.bottom + GAP_PX;
  if (y + ESTIMATED_MENU_HEIGHT_PX > viewportHeight - GAP_PX) {
    y = isLarge
      ? viewportHeight - ESTIMATED_MENU_HEIGHT_PX - GAP_PX
      : rect.top - ESTIMATED_MENU_HEIGHT_PX - GAP_PX;
  }
  y = Math.max(GAP_PX, y);

  return { x, y };
}

interface MascotMenuProps {
  /** Something it has with it that can be put away. */
  held?: {
    label: string;
    isHeld: boolean;
    onChange: (isHeld: boolean) => void;
  };
  children: ReactNode;
}

/** A right click on the user's GAIA, or holding it on a touch screen, offers to customise it. */
export function MascotMenu({ held, children }: Readonly<MascotMenuProps>) {
  const customise = useContext(CustomiseContext);
  const { name } = useMascot();
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const [menuPosition, setMenuPosition] = useState<{
    x: number;
    y: number;
  } | null>(null);

  const openMenuFromElement = useCallback((element: HTMLElement) => {
    preloadCustomiser();
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement
        ? document.activeElement
        : null;
    setMenuPosition(computeMenuPosition(element.getBoundingClientRect()));
  }, []);

  const handleContextMenu = useCallback(
    (event: MouseEvent<HTMLDivElement>) => {
      event.preventDefault();
      event.stopPropagation();
      openMenuFromElement(event.currentTarget);
    },
    [openMenuFromElement],
  );

  const handleKeyDown = useCallback(
    (event: KeyboardEvent<HTMLDivElement>) => {
      if (
        event.key === "ContextMenu" ||
        (event.shiftKey && event.key === "F10")
      ) {
        event.preventDefault();
        event.stopPropagation();
        openMenuFromElement(event.currentTarget);
      }
    },
    [openMenuFromElement],
  );

  const closeMenu = useCallback(() => {
    setMenuPosition(null);
    previousFocusRef.current?.focus();
    previousFocusRef.current = null;
  }, []);

  if (!customise) return children;
  return (
    <>
      <div
        className="size-fit"
        onContextMenu={handleContextMenu}
        onKeyDown={handleKeyDown}
      >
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
