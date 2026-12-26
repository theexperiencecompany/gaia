import { Component, type ErrorInfo, type ReactNode } from "react";

interface BoundaryProps {
  /** What stands in when what is inside breaks. */
  fallback: ReactNode;
  children: ReactNode;
}

/** Nobody is ever kept from signing in: when the moving window breaks, the plain one takes its place. */
export class Boundary extends Component<BoundaryProps, { isBroken: boolean }> {
  override state = { isBroken: false };

  static getDerivedStateFromError() {
    return { isBroken: true };
  }

  override componentDidCatch(error: Error, { componentStack }: ErrorInfo) {
    console.error("[first-launch] the opening broke:", error, componentStack);
  }

  override render() {
    return this.state.isBroken ? this.props.fallback : this.props.children;
  }
}
