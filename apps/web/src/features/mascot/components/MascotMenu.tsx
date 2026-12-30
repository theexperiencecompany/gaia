"use client";

import { PencilEdit02Icon } from "@icons";
import {
  createContext,
  type MouseEvent,
  type ReactNode,
  useContext,
  useState,
} from "react";
import {
  ContextMenu,
  ContextMenuCheckboxItem,
  ContextMenuContent,
  ContextMenuItem,
  ContextMenuTrigger,
} from "@/components/ui/context-menu";
import { useMascot } from "@/features/mascot/hooks/useMascot";
import { preloadCustomiser } from "@/features/mascot/lib/customiserCode";
import { clientLazy } from "@/lib/clientLazy";

const MascotModal = clientLazy(() =>
  import("@/features/mascot/components/MascotModal").then((m) => ({
    default: m.MascotModal,
  })),
);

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

/** Open the menu next to GAIA, wherever on it the click was, and never over its face. */
function openBeside(event: MouseEvent<HTMLElement>) {
  if (!event.nativeEvent.isTrusted) return;
  event.preventDefault();
  event.stopPropagation();
  const { left, right, top, bottom, width, height } =
    event.currentTarget.getBoundingClientRect();
  const isLarge = width > LARGE_PX;
  event.target.dispatchEvent(
    new window.MouseEvent("contextmenu", {
      bubbles: true,
      cancelable: true,
      clientX: isLarge ? right + GAP_PX : left,
      clientY: isLarge ? top + height / 3 : bottom + GAP_PX,
    }),
  );
}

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
  if (!customise) return children;
  return (
    <ContextMenu onOpenChange={(isOpen) => isOpen && preloadCustomiser()}>
      <ContextMenuTrigger asChild>
        <div className="size-fit" onContextMenuCapture={openBeside}>
          {children}
        </div>
      </ContextMenuTrigger>
      <ContextMenuContent>
        <ContextMenuItem onSelect={customise}>
          <PencilEdit02Icon />
          Customise {name}
        </ContextMenuItem>
        {held && (
          <ContextMenuCheckboxItem
            checked={held.isHeld}
            onCheckedChange={held.onChange}
          >
            {held.label}
          </ContextMenuCheckboxItem>
        )}
      </ContextMenuContent>
    </ContextMenu>
  );
}
