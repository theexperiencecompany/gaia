"use client";

import { surfaceVariants } from "@shared/cards/surface";
import { AnimatePresence, useInView } from "motion/react";
import * as m from "motion/react-m";
import { useEffect, useRef, useState } from "react";

// ─── Types ─────────────────────────────────────────────────────────────────────

interface DemoSkill {
  id: string;
  name: string;
  description: string;
  status: "installed" | "animated";
}

// ─── Data ──────────────────────────────────────────────────────────────────────

const SKILLS: DemoSkill[] = [
  {
    id: "gmail",
    name: "Gmail Workflows",
    description: "Automate inbox triage and replies",
    status: "installed",
  },
  {
    id: "github",
    name: "GitHub PRs",
    description: "Review, summarize, and comment on pull requests",
    status: "installed",
  },
  {
    id: "slack",
    name: "Slack Digest",
    description: "Daily channel summaries and thread monitoring",
    status: "installed",
  },
  {
    id: "notion",
    name: "Notion Sync",
    description: "Sync tasks and notes with Notion workspace",
    status: "animated",
  },
];

// ─── Installed Badge ───────────────────────────────────────────────────────────

function InstalledBadge() {
  return (
    <span className="shrink-0 text-xs font-medium text-success">
      ✓ Installed
    </span>
  );
}

// ─── Animating Badge ──────────────────────────────────────────────────────────

interface AnimatingBadgeProps {
  started: boolean;
  onComplete: () => void;
}

function AnimatingBadge({
  started,
  onComplete,
}: Readonly<AnimatingBadgeProps>) {
  return (
    <div className="shrink-0 w-24 h-4 rounded-full bg-control overflow-hidden">
      {started && (
        <m.div
          className="h-full rounded-full bg-tag-cyan"
          initial={{ width: "0%" }}
          animate={{ width: "100%" }}
          transition={{ duration: 1.5, ease: "easeInOut" }}
          onAnimationComplete={onComplete}
        />
      )}
    </div>
  );
}

// ─── DemoSkill Row ─────────────────────────────────────────────────────────────────

interface SkillRowProps {
  skill: DemoSkill;
  isLast: boolean;
  animationStarted: boolean;
  onBarComplete: () => void;
  showDone: boolean;
}

function SkillRow({
  skill,
  isLast,
  animationStarted,
  onBarComplete,
  showDone,
}: Readonly<SkillRowProps>) {
  return (
    <div
      className={`flex items-center gap-3 py-3 ${!isLast ? "border-b border-line" : ""}`}
    >
      <div className="rounded-lg bg-control w-8 h-8 shrink-0 flex items-center justify-center">
        <span className="text-xs font-semibold text-ink-body">
          {skill.name[0]}
        </span>
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-sm font-medium text-ink">{skill.name}</p>
        <p className="text-xs text-ink-faint">{skill.description}</p>
      </div>
      <AnimatePresence mode="wait">
        {skill.status === "installed" ? (
          <InstalledBadge key="badge" />
        ) : showDone ? (
          <m.span
            key="done"
            className="shrink-0 text-xs font-medium text-success"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            transition={{ duration: 0.3 }}
          >
            ✓ Installed
          </m.span>
        ) : (
          <m.div key="bar" exit={{ opacity: 0 }} transition={{ duration: 0.2 }}>
            <AnimatingBadge
              started={animationStarted}
              onComplete={onBarComplete}
            />
          </m.div>
        )}
      </AnimatePresence>
    </div>
  );
}

// ─── Main Component ────────────────────────────────────────────────────────────

export default function SkillsDemo() {
  const containerRef = useRef<HTMLDivElement>(null);
  const isInView = useInView(containerRef, { once: true, margin: "-50px" });
  const [barStarted, setBarStarted] = useState(false);
  const [showDone, setShowDone] = useState(false);

  useEffect(() => {
    if (!isInView) return;

    const timer = setTimeout(() => {
      setBarStarted(true);
    }, 500);

    return () => clearTimeout(timer);
  }, [isInView]);

  function handleBarComplete() {
    setShowDone(true);
  }

  return (
    <div
      ref={containerRef}
      className={surfaceVariants({ pad: "none", className: "px-4" })}
    >
      {SKILLS.map((skill, index) => (
        <SkillRow
          key={skill.id}
          skill={skill}
          isLast={index === SKILLS.length - 1}
          animationStarted={skill.status === "animated" ? barStarted : false}
          onBarComplete={handleBarComplete}
          showDone={skill.status === "animated" ? showDone : false}
        />
      ))}
    </div>
  );
}
