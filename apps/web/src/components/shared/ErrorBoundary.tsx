"use client";

import { Home01Icon } from "@icons";
import React from "react";
import { ChevronLeft } from "@/components/shared/icons";
import { track } from "@/lib/analytics";
import { reportToSentry } from "@/lib/observability/reportToSentry";

interface ErrorBoundaryProps {
  children: React.ReactNode;
  /** Replaces the full-screen page, for a boundary that guards one item. */
  fallback?: React.ReactNode;
  /** A new value clears the error and retries the render. */
  resetKey?: unknown;
  /** Tags the error report with what this boundary guards. */
  scope?: string;
  onError?: (error: Error) => void;
}

interface ErrorBoundaryState {
  hasError: boolean;
  error: Error | null;
}

class ErrorBoundary extends React.Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  constructor(props: ErrorBoundaryProps) {
    super(props);
    this.state = { hasError: false, error: null };
  }

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    // Update state to display fallback UI
    return { hasError: true, error };
  }

  override componentDidUpdate(prevProps: ErrorBoundaryProps) {
    if (this.state.hasError && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ hasError: false, error: null });
    }
  }

  override componentDidCatch(error: Error, errorInfo: React.ErrorInfo) {
    const { scope, onError } = this.props;
    console.error("Error caught in Error Boundary:", error, errorInfo);
    onError?.(error);

    // Full diagnostics go to the console and Sentry; error.message/stack can
    // carry user content, so analytics only gets the stable error type.
    reportToSentry(error, {
      tags: scope ? { error_boundary: scope } : undefined,
      extra: { componentStack: errorInfo.componentStack },
    });
    track("error:occurred", { error_type: "react_error_boundary" });
  }

  override render() {
    if (this.state.hasError) {
      if (this.props.fallback !== undefined) return this.props.fallback;
      return (
        <div className="on-media fixed top-0 left-0 flex h-screen max-h-screen w-screen flex-col items-center justify-center bg-linear-to-b from-accent to-scrim">
          <h1 className="text-3xl font-bold text-ink-strong">
            Something went wrong!
          </h1>
          {this.state.error?.message && (
            <p className="mt-2 text-lg text-ink-muted">
              {this.state.error.message}
            </p>
          )}
          <div className="flex items-center gap-4 pt-5">
            <button
              type="button"
              className="flex gap-2 rounded-lg bg-void p-2 px-3 text-on-dark transition-opacity hover:opacity-80"
              onClick={() => window.location.replace("/")}
            >
              <Home01Icon width={20} />
              <span>Home</span>
            </button>
            <button
              type="button"
              className="flex gap-2 rounded-lg bg-sheet p-2 px-3 font-medium text-on-bright transition-opacity hover:opacity-80"
              onClick={() => window.history.back()}
            >
              <ChevronLeft width={20} /> Back
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}

export default ErrorBoundary;
