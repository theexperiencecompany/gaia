"use client";

import { SearchField, Tabs } from "@heroui/react";
import {
  FolderLibraryIcon,
  PlusSignIcon,
  PuzzleIcon,
  Search01Icon,
} from "@icons";
import { useInstalledSkills } from "@shared/settings";
import type { ComponentType } from "react";
import { useEffect, useMemo, useState } from "react";
import { ConfirmationDialog } from "@/components/shared/ConfirmationDialog";
import { inputVariants } from "@/components/shared/controlVariants";
import { GaiaButton } from "@/components/shared/GaiaButton";
import { shapeVariants } from "@/components/shared/shape";
import { tabsVariants } from "@/components/shared/tabsVariants";
import { useConfirmation } from "@/hooks/useConfirmation";
import { track } from "@/lib/analytics";
import { toast } from "@/lib/toast";
import { skillsApi } from "../api/skillsApi";
import type { Skill } from "../api/types";

import { buildTargetMap } from "../utils";
import { BuiltinSkillsList } from "./BuiltinSkillsList";
import { SkillEditorModal } from "./SkillEditorModal";
import type { SkillPreview } from "./SkillPreviewModal";
import { SkillPreviewModal } from "./SkillPreviewModal";
import { SkillsList } from "./SkillsList";

const pageTabs = tabsVariants({
  variant: "solid",
  color: "accent",
  shape: "pill",
});

export default function SkillsManagement() {
  const { skills, targets, loading, refetch, setEnabled, removeSkill } =
    useInstalledSkills(skillsApi, toast);
  const [tab, setTab] = useState("yours");
  const [query, setQuery] = useState("");
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingSkill, setEditingSkill] = useState<Skill | null>(null);
  const [previewSkill, setPreviewSkill] = useState<SkillPreview | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const { confirm, confirmationProps } = useConfirmation();

  const targetByValue = useMemo(() => buildTargetMap(targets), [targets]);

  // Debounce so a search event fires per pause, not per keystroke.
  useEffect(() => {
    if (!query.trim()) return;
    const timer = setTimeout(() => {
      track("skill:searched", {});
    }, 500);
    return () => clearTimeout(timer);
  }, [query]);

  const openCreate = () => {
    setEditingSkill(null);
    setEditorOpen(true);
  };
  const openEdit = (skill: Skill) => {
    setEditingSkill(skill);
    setEditorOpen(true);
  };
  const openView = (skill: Skill) => {
    const meta = targetByValue.get(skill.target);
    setPreviewSkill({
      name: skill.name,
      description: skill.description,
      body: skill.body_content ?? "",
      groupLabel: meta?.label ?? skill.target,
      icon: meta?.icon ?? skill.target,
    });
  };

  const handleDelete = async (skill: Skill) => {
    const confirmed = await confirm({
      title: `Delete "${skill.name}"?`,
      message:
        "This permanently removes the skill and its files. This can't be undone.",
      confirmText: "Delete",
      cancelText: "Cancel",
      variant: "destructive",
    });
    if (!confirmed) return;
    setDeletingId(skill.id);
    await removeSkill(skill);
    setDeletingId(null);
  };

  return (
    <div className="flex h-full flex-col gap-4">
      <div>
        <h2 className="text-xl font-semibold text-ink-strong">Skills</h2>
        <p className="mt-1 text-sm text-ink-muted">
          Reusable workflows your assistant can follow, scoped to where they
          run.
        </p>
      </div>

      {/* Tabs, search, and New skill share one row. */}
      <div className="flex items-center gap-3">
        <Tabs
          className={pageTabs.base({
            className: shapeVariants({ shape: "pill", className: "shrink-0" }),
          })}
          variant="primary"
          selectedKey={tab}
          onSelectionChange={(key) => setTab(key as string)}
        >
          <Tabs.ListContainer>
            <Tabs.List aria-label="Skills" className={pageTabs.tabList()}>
              <Tabs.Tab id="yours" className={pageTabs.tab()}>
                <TabTitle icon={PuzzleIcon} label="Your Skills" />
                <Tabs.Indicator className={pageTabs.tabIndicator()} />
              </Tabs.Tab>
              <Tabs.Tab id="builtin" className={pageTabs.tab()}>
                <TabTitle icon={FolderLibraryIcon} label="Built-in" />
                <Tabs.Indicator className={pageTabs.tabIndicator()} />
              </Tabs.Tab>
            </Tabs.List>
          </Tabs.ListContainer>
        </Tabs>
        <div className="flex-1" />
        <SearchField
          aria-label="Search skills"
          value={query}
          onChange={setQuery}
          className={inputVariants({ size: "sm", className: "max-w-56" })}
        >
          <SearchField.Group>
            <SearchField.SearchIcon>
              <Search01Icon className="size-4 text-ink-faint" />
            </SearchField.SearchIcon>
            <SearchField.Input placeholder="Search skills" />
            <SearchField.ClearButton />
          </SearchField.Group>
        </SearchField>
        <GaiaButton
          size="sm"
          shape="md"
          className="shrink-0"
          onPress={openCreate}
          variant="primary"
        >
          <PlusSignIcon className="size-4" />
          New skill
        </GaiaButton>
      </div>

      <div className="min-h-0 flex-1">
        {tab === "yours" ? (
          <SkillsList
            skills={skills}
            targetByValue={targetByValue}
            loading={loading}
            query={query}
            deletingId={deletingId}
            onCreate={openCreate}
            onView={openView}
            onEdit={openEdit}
            onToggle={setEnabled}
            onDelete={handleDelete}
          />
        ) : (
          <BuiltinSkillsList query={query} />
        )}
      </div>

      <SkillEditorModal
        isOpen={editorOpen}
        onClose={() => setEditorOpen(false)}
        onSaved={() => {
          void refetch();
          setTab("yours");
        }}
        targets={targets}
        skill={editingSkill}
      />
      <SkillPreviewModal
        skill={previewSkill}
        onClose={() => setPreviewSkill(null)}
      />
      <ConfirmationDialog {...confirmationProps} />
    </div>
  );
}

interface TabTitleProps {
  icon: ComponentType<{ className?: string }>;
  label: string;
}

function TabTitle({ icon: Icon, label }: Readonly<TabTitleProps>) {
  return (
    <div className="flex items-center gap-2">
      <Icon className="size-4" />
      <span>{label}</span>
    </div>
  );
}
