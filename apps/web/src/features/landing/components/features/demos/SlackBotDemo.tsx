"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { SlackDemoBase } from "@/features/landing/components/demo/SlackDemoBase";

export default function SlackBotDemo() {
  const phase1Content = (
    <div className="space-y-1">
      <p className="text-sm text-ink-body">
        It&apos;s Monday morning. I can post the weekly metrics summary to{" "}
        <span className="font-semibold text-ink">#general</span>. Want me to go
        ahead?
      </p>
    </div>
  );

  const phase3Response = (
    <div className="space-y-3">
      <p className="text-sm text-ink-body">
        Here&apos;s your weekly metrics summary:
      </p>
      <div className={surfaceVariants()}>
        <p className="mb-3 text-sm font-semibold text-ink">
          Weekly Metrics: Mar 17 to 23
        </p>
        <div className="space-y-2">
          <div
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className: "flex items-center justify-between",
            })}
          >
            <span className="text-xs text-ink-muted">Active Users</span>
            <span className="text-xs font-semibold text-success">
              +12% &nbsp;4,821
            </span>
          </div>
          <div
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className: "flex items-center justify-between",
            })}
          >
            <span className="text-xs text-ink-muted">Revenue</span>
            <span className="text-xs font-semibold text-success">
              +8% &nbsp;$34,200
            </span>
          </div>
          <div
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className: "flex items-center justify-between",
            })}
          >
            <span className="text-xs text-ink-muted">Churn Rate</span>
            <span className="text-xs font-semibold text-warning">
              2.1% &nbsp;-0.3pp
            </span>
          </div>
          <div
            className={surfaceVariants({
              tone: "inset",
              size: "sm",
              className: "flex items-center justify-between",
            })}
          >
            <span className="text-xs text-ink-muted">Support Tickets</span>
            <span className="text-xs font-semibold text-ink-body">
              142 resolved
            </span>
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <SlackDemoBase
      channel="general"
      phase1Content={phase1Content}
      phase1Time="9:01 AM"
      phase2Time="9:02 AM"
      phase2Question="post our weekly metrics summary to this channel"
      phase3Time="9:02 AM"
      phase3Response={phase3Response}
      eagerFirstLogo
    />
  );
}
