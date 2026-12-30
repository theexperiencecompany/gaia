"use client";

import {
  type ComponentProps,
  type ComponentType,
  createElement,
  type LazyExoticComponent,
  lazy,
  type ReactNode,
  Suspense,
  useSyncExternalStore,
} from "react";

type LazyTarget = Parameters<typeof lazy>[0] extends () => Promise<{
  default: infer C;
}>
  ? C
  : never;

const noopUnsubscribe = () => {
  /* static external store never emits */
};
const emptySubscribe = () => noopUnsubscribe;
const getClientSnapshot = () => true;
const getServerSnapshot = () => false;

function ClientLazyGate({
  fallback,
  children,
}: Readonly<{ fallback: ReactNode; children: ReactNode }>) {
  const isClient = useSyncExternalStore(
    emptySubscribe,
    getClientSnapshot,
    getServerSnapshot,
  );
  if (!isClient) return <>{fallback}</>;
  return <Suspense fallback={fallback}>{children}</Suspense>;
}

function renderClientLazy<T extends LazyTarget>(
  LazyComponent: LazyExoticComponent<T>,
  fallback: ReactNode,
  props: ComponentProps<T>,
) {
  return (
    <ClientLazyGate fallback={fallback}>
      {createElement(LazyComponent, props)}
    </ClientLazyGate>
  );
}

/**
 * Client-only lazy component backed by native `React.lazy`.
 * Defers SSR and dev compilation until mounted while emitting async prod chunks.
 */
export function clientLazy<T extends LazyTarget>(
  loader: () => Promise<{ default: T }>,
  fallback: ReactNode = null,
): ComponentType<ComponentProps<T>> {
  const LazyComponent = lazy(loader);
  return renderClientLazy.bind(null, LazyComponent, fallback) as ComponentType<
    ComponentProps<T>
  >;
}
