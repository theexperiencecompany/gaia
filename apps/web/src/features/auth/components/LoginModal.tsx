"use client";

import { Modal } from "@heroui/react";
import { Login02Icon } from "@icons";
import { RaisedButton } from "@/components/ui/raised-button";
import {
  DESKTOP_LOGIN_PATH,
  LOGIN_PATH,
  SIGNUP_PATH,
} from "@/features/auth/constants";
import {
  useLoginModal,
  useLoginModalActions,
} from "@/features/auth/hooks/useLoginModal";
import { loginHref } from "@/features/auth/utils/loginHref";
import { useElectron } from "@/hooks/useElectron";
import { usePathname, useRouter } from "@/i18n/navigation";
import { track } from "@/lib/analytics";

// Routes where login modal should NOT be dismissable (main app routes that require auth)
const NON_DISMISSABLE_ROUTE_PREFIXES = [
  "/c",
  "/integrations",
  "/workflows",
  "/todos",
  "/onboarding",
  "/settings",
  "/pins",
  "/redirect",
  "/dashboard",
];

const isNonDismissableRoute = (pathname: string): boolean => {
  return NON_DISMISSABLE_ROUTE_PREFIXES.some(
    (prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`),
  );
};

export default function LoginModal() {
  const isOpen = useLoginModal();
  const { setLoginModalOpen } = useLoginModalActions();
  const pathname = usePathname();

  if (pathname === LOGIN_PATH || pathname === SIGNUP_PATH) return null;

  // Allow dismissing everywhere EXCEPT main app routes (which require auth)
  const canDismiss = !isNonDismissableRoute(pathname);

  return (
    <Modal isOpen={isOpen} onOpenChange={(v) => setLoginModalOpen(v)}>
      <Modal.Backdrop
        isDismissable={canDismiss}
        isKeyboardDismissDisabled={!canDismiss}
        variant="blur"
      >
        <Modal.Container placement="center" size="md">
          <Modal.Dialog className="outline-none" aria-label="Login">
            <Modal.CloseTrigger aria-label="Close" />
            <Modal.Body>
              <div className="flex flex-col gap-3 p-4">
                <div className="mb-3 space-y-3 text-center">
                  <div className="text-5xl font-medium">Login</div>
                  <div className="text-base text-ink-body">
                    Please login to continue your journey with GAIA.
                  </div>
                </div>
                <SignInButton onSignIn={() => setLoginModalOpen(false)} />
              </div>
            </Modal.Body>
          </Modal.Dialog>
        </Modal.Container>
      </Modal.Backdrop>
    </Modal>
  );
}

function SignInButton({ onSignIn }: Readonly<{ onSignIn: () => void }>) {
  const router = useRouter();
  const { isElectron } = useElectron();
  // The desktop app has a card of its own there.
  const destination = isElectron ? DESKTOP_LOGIN_PATH : LOGIN_PATH;

  return (
    <RaisedButton
      className="text-base w-full"
      onClick={() => {
        track("navigation:cta_clicked", {
          location: "login_modal",
          destination,
        });
        onSignIn();
        const { pathname, search } = window.location;
        router.push(isElectron ? destination : loginHref(pathname + search));
      }}
    >
      <Login02Icon width={22} height={22} />
      Sign in
    </RaisedButton>
  );
}
