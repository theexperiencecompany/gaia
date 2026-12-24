import { useCallback, useEffect, useState } from "react";
import type {
  Skill,
  SkillListResponse,
  SkillTarget,
  SkillTargetsResponse,
} from "../api/generated";

/** The app's calls for a user's installed skills. */
export interface SkillsApi {
  listSkills: () => Promise<SkillListResponse>;
  listTargets: () => Promise<SkillTargetsResponse>;
  enableSkill: (skillId: string) => Promise<void>;
  disableSkill: (skillId: string) => Promise<void>;
  deleteSkill: (skillId: string) => Promise<void>;
}

interface Notify {
  success: (message: string) => unknown;
  error: (message: string) => unknown;
}

interface InstalledSkills {
  skills: Skill[];
  targets: SkillTarget[];
  loading: boolean;
  /** The skills could not be read: the list is unknown, not empty. */
  hasFailed: boolean;
  refetch: () => Promise<void>;
  setEnabled: (skill: Skill, enabled: boolean) => Promise<void>;
  removeSkill: (skill: Skill) => Promise<boolean>;
}

/**
 * Loads the user's installed skills plus the targets they can run in, and
 * exposes enable/disable/delete actions with optimistic local updates.
 */
export function useInstalledSkills(
  skillsApi: SkillsApi,
  toast: Notify,
): InstalledSkills {
  const [skills, setSkills] = useState<Skill[]>([]);
  const [targets, setTargets] = useState<SkillTarget[]>([]);
  const [loading, setLoading] = useState(true);
  const [hasFailed, setHasFailed] = useState(false);

  const refetch = useCallback(async () => {
    try {
      const [list, targetsResponse] = await Promise.all([
        skillsApi.listSkills(),
        skillsApi.listTargets(),
      ]);
      setSkills(list.skills);
      setTargets(targetsResponse.targets);
      setHasFailed(false);
    } catch {
      setHasFailed(true);
    } finally {
      setLoading(false);
    }
  }, [skillsApi]);

  useEffect(() => {
    refetch();
  }, [refetch]);

  const setEnabled = useCallback(
    async (skill: Skill, enabled: boolean) => {
      setSkills((prev) =>
        prev.map((s) => (s.id === skill.id ? { ...s, enabled } : s)),
      );
      try {
        if (enabled) await skillsApi.enableSkill(skill.id);
        else await skillsApi.disableSkill(skill.id);
      } catch {
        setSkills((prev) =>
          prev.map((s) =>
            s.id === skill.id ? { ...s, enabled: !enabled } : s,
          ),
        );
        toast.error(
          `Failed to ${enabled ? "enable" : "disable"} "${skill.name}"`,
        );
      }
    },
    [skillsApi, toast],
  );

  const removeSkill = useCallback(
    async (skill: Skill) => {
      try {
        await skillsApi.deleteSkill(skill.id);
        setSkills((prev) => prev.filter((s) => s.id !== skill.id));
        toast.success(`Deleted "${skill.name}"`);
        return true;
      } catch {
        toast.error(`Failed to delete "${skill.name}"`);
        return false;
      }
    },
    [skillsApi, toast],
  );

  return {
    skills,
    targets,
    loading,
    hasFailed,
    refetch,
    setEnabled,
    removeSkill,
  };
}
