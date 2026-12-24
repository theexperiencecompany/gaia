import { ArrowRight02Icon } from "@icons";
import { surfaceVariants } from "@shared/cards/surface";
import { getToolCategoryIcon } from "@/features/chat/utils/toolIcons";

export default function FeatureDigestCard() {
  return (
    <div className={surfaceVariants()}>
      <div className="mb-3 flex items-center gap-2">
        {getToolCategoryIcon("linear", {
          width: 14,
          height: 14,
          showBackground: false,
        })}
        <span className="text-sm font-medium text-ink">
          Feature Digest: this week
        </span>
        <span className="flex items-center gap-1 text-2xs text-ink-faint">
          11 requests <ArrowRight02Icon width={10} height={10} /> 4 themes
        </span>
      </div>

      <div
        className={surfaceVariants({
          tone: "inset",
          size: "sm",
          className: "space-y-0.5",
        })}
      >
        {/* Group 1: API & Integrations */}
        <div className="pb-2.5">
          <div className="flex items-center gap-1.5 mb-0.5">
            <span className="text-xs font-medium text-ink-body">
              API &amp; Integrations (5 requests)
            </span>
            <span className="rounded-full bg-warning-soft px-1.5 py-0.5 text-3xs text-warning">
              High Volume
            </span>
          </div>
          <p className="text-xs text-ink-muted">
            &quot;REST API access&quot; × 3 · &quot;Zapier integration&quot; × 2
          </p>
          <p className="flex items-center gap-1 text-xs text-accent">
            <ArrowRight02Icon width={11} height={11} />
            ENG-461 created
          </p>
        </div>

        {/* Group 2: Mobile Experience */}
        <div className="border-t border-line pt-2.5 pb-2.5">
          <div className="flex items-center gap-1.5 mb-0.5">
            <span className="text-xs font-medium text-ink-body">
              Mobile Experience (3 requests)
            </span>
          </div>
          <p className="text-xs text-ink-muted">
            &quot;iOS app&quot; × 2 · &quot;offline mode&quot; × 1
          </p>
          <p className="flex items-center gap-1 text-xs text-ink-faint">
            <ArrowRight02Icon width={11} height={11} />
            ENG-462 created (roadmap Q3)
          </p>
        </div>

        {/* Group 3: Reporting & Export */}
        <div className="border-t border-line pt-2.5 pb-2.5">
          <div className="flex items-center gap-1.5 mb-0.5">
            <span className="text-xs font-medium text-ink-body">
              Reporting &amp; Export (2 requests)
            </span>
          </div>
          <p className="text-xs text-ink-muted">
            &quot;CSV export&quot; × 1 · &quot;custom dashboards&quot; × 1
          </p>
          <p className="flex items-center gap-1 text-xs text-ink-faint">
            <ArrowRight02Icon width={11} height={11} />
            ENG-463 created
          </p>
        </div>

        {/* Group 4: SSO / Enterprise Auth */}
        <div className="border-t border-line pt-2.5">
          <div className="flex items-center gap-1.5 mb-0.5">
            <span className="text-xs font-medium text-ink-body">
              SSO / Enterprise Auth (1 request)
            </span>
            <span className="rounded-full bg-danger-soft px-1.5 py-0.5 text-3xs text-danger">
              High Priority
            </span>
          </div>
          <p className="text-xs text-ink-muted">
            &quot;SAML SSO&quot;: from enterprise prospect
          </p>
          <p className="flex items-center gap-1 text-xs text-accent">
            <ArrowRight02Icon width={11} height={11} />
            ENG-464 created
          </p>
        </div>
      </div>
    </div>
  );
}
