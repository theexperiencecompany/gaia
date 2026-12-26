"use client";

import dynamic from "next/dynamic";
import { useState } from "react";
import { useLoginModal } from "@/features/auth/hooks/useLoginModal";

const LoginModal = dynamic(() => import("./LoginModal"), { ssr: false });

/** The login window, downloaded the first time it opens and kept from then on, so it can animate out. */
export function LazyLoginModal() {
  const isOpen = useLoginModal();
  const [hasOpened, setHasOpened] = useState(isOpen);
  if (isOpen && !hasOpened) setHasOpened(true);
  return hasOpened ? <LoginModal /> : null;
}
