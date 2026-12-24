import { useCallback, useContext, useEffect, useRef, useState } from "react";
import { ReconnectVersionContext } from "src/app/isOnlineProvider/IsOnlineProvider";
import { fetchSkills } from "./utils/fetchSkills";
import { Experience, Skill } from "src/experiences/experienceService/experiences.types";
import ExperienceService from "src/experiences/experienceService/experienceService";
import {
  isSessionLinkingSkills,
  markSessionLinkingSkills,
  subscribeSessionSkillsLinked,
} from "src/experiences/ExperiencesDrawerProvider";
import { routerPaths } from "src/app/routerPaths";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import authenticationStateService from "src/auth/services/AuthenticationState.service";
import UserMeService from "src/userMe/UserMeService";
import ChatService from "src/chat/ChatService/ChatService";
import type { UserSectorEngagementItem } from "src/careerExplorer/services/CareerExplorerService";
import type { ModuleSummary } from "src/careerReadiness/types";
import type { CurrentPhase } from "src/chat/chatProgressbar/types";

export interface UserProfileData {
  name: string | null;
  email: string | null;
  termsAcceptedDate: Date | null;
  language: string | null;
  location: string | null;
  school: string | null;
  program: string | null;
  year: string | null;
  skills: Skill[];
  educationSkills: Skill[];
  programmeSkills: string[];
  totalExperiences: number;
  exploredExperiences: number;
  experiences: Experience[];
  modules: ModuleSummary[];
  skillsInterestsProgress: number;
  conversationPhase: CurrentPhase | null;
  careerExplorerSectors: UserSectorEngagementItem[];
}

export interface UseUserProfileResult {
  profileData: UserProfileData;
  refreshProfileData: () => void;
  isLoading: boolean;
  isLoadingSecurity: boolean;
  isLoadingPreferences: boolean;
  isLoadingProfile: boolean;
  isLoadingSkills: boolean;
  isLoadingModules: boolean;
  isLoadingCareerExplorer: boolean;
  errors: {
    security: Error | null;
    preferences: Error | null;
    profile: Error | null;
    skills: Error | null;
    modules: Error | null;
    careerExplorer: Error | null;
  };
  refreshModules: () => void;
}

const getHashRoutePath = (hash: string): string => {
  const withoutHash = hash.replace(/^#/, "");
  const pathOnly = withoutHash.split(/[?#]/, 1)[0] || "/";
  const normalized = pathOnly.startsWith("/") ? pathOnly : `/${pathOnly}`;
  return (normalized.replace(/\/+$/, "") || "/").toLowerCase();
};

/**
 * Hook to fetch and manage user profile data.
 *
 * Uses two consolidated backend endpoints to replace the previous 5 separate calls:
 *   - GET /users/me/profile  → personal data + programme skills
 *   - GET /users/me/progress → chat progress % + career readiness modules + sector engagement
 *
 * Skills from experiences (fetchSkills) remain separate since they aggregate
 * across multiple sessions client-side.
 */
export const useUserProfile = (): UseUserProfileResult => {
  const reconnectVersion = useContext(ReconnectVersionContext);
  const [profileRefreshVersion, setProfileRefreshVersion] = useState(0);
  const healedSessionKeysRef = useRef<Set<string>>(new Set());
  const isMountedRef = useRef(true);
  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
    };
  }, []);
  useEffect(() => {
    healedSessionKeysRef.current.clear();
  }, [reconnectVersion]);
  // Individual loading states
  const [isLoadingSecurity, setIsLoadingSecurity] = useState(true);
  const [isLoadingPreferences, setIsLoadingPreferences] = useState(true);
  const [isLoadingProfile, setIsLoadingProfile] = useState(true);
  const [isLoadingSkills, setIsLoadingSkills] = useState(true);
  // isLoadingModules and isLoadingCareerExplorer are now part of the progress fetch
  // but kept as separate flags for backwards-compatible granularity
  const [isLoadingModules, setIsLoadingModules] = useState(true);
  const [isLoadingCareerExplorer, setIsLoadingCareerExplorer] = useState(true);

  // Individual data states
  const [securityData, setSecurityData] = useState<{ email: string | null }>({ email: null });
  const [preferencesData, setPreferencesData] = useState<{ termsAcceptedDate: Date | null; language: string | null }>({
    termsAcceptedDate: null,
    language: null,
  });
  const [personalData, setPersonalData] = useState<{
    name: string | null;
    location: string | null;
    school: string | null;
    program: string | null;
    year: string | null;
  }>({
    name: null,
    location: null,
    school: null,
    program: null,
    year: null,
  });
  const [skills, setSkills] = useState<Skill[]>([]);
  const [educationSkills, setEducationSkills] = useState<Skill[]>([]);
  const [programmeSkills, setProgrammeSkills] = useState<string[]>([]);
  const [totalExperiences, setTotalExperiences] = useState<number>(0);
  const [exploredExperiences, setExploredExperiences] = useState<number>(0);
  const [experiences, setExperiences] = useState<Experience[]>([]);
  const [modules, setModules] = useState<ModuleSummary[]>([]);
  const [skillsInterestsProgress, setSkillsInterestsProgress] = useState<number>(0);
  const [conversationPhase, setConversationPhase] = useState<CurrentPhase | null>(null);
  const [careerExplorerSectors, setCareerExplorerSectors] = useState<UserSectorEngagementItem[]>([]);

  // Individual error states
  const [errors, setErrors] = useState<{
    security: Error | null;
    preferences: Error | null;
    profile: Error | null;
    skills: Error | null;
    modules: Error | null;
    careerExplorer: Error | null;
  }>({
    security: null,
    preferences: null,
    profile: null,
    skills: null,
    modules: null,
    careerExplorer: null,
  });

  const refreshProfileData = useCallback(() => {
    setProfileRefreshVersion((version) => version + 1);
  }, []);

  const refreshSkillsOnly = useCallback(async () => {
    try {
      const refreshedSkills = await fetchSkills();
      if (!isMountedRef.current) return;
      setSkills(refreshedSkills.workSkills);
      setTotalExperiences(refreshedSkills.totalExperiences ?? 0);
      setExploredExperiences(refreshedSkills.exploredExperiences ?? 0);
      setExperiences(refreshedSkills.experiences ?? []);
    } catch (error) {
      console.error("Failed to refresh skills after linking:", error);
    }
  }, []);

  useEffect(() => {
    return subscribeSessionSkillsLinked(() => {
      if (!authenticationStateService.getInstance().getUser()?.id || !isMountedRef.current) return;
      void refreshSkillsOnly();
    });
  }, [refreshSkillsOnly]);

  // Effect 1: Read security data (email) from auth state — no API call
  useEffect(() => {
    try {
      setIsLoadingSecurity(true);
      setErrors((prev) => ({ ...prev, security: null }));

      const authenticatedUser = authenticationStateService.getInstance().getUser();
      if (!authenticatedUser) {
        console.warn("useUserProfile: no authenticated user, skipping security data fetch");
        return;
      }
      setSecurityData({ email: authenticatedUser.email });
    } catch (error) {
      console.error("Error reading security data:", error);
      setErrors((prev) => ({ ...prev, security: error as Error }));
    } finally {
      setIsLoadingSecurity(false);
    }
  }, [profileRefreshVersion]);

  // Effect 2: Read user preferences (terms date, language) from client-side cache — no API call
  useEffect(() => {
    try {
      setIsLoadingPreferences(true);
      setErrors((prev) => ({ ...prev, preferences: null }));

      const userPreferences = UserPreferencesStateService.getInstance().getUserPreferences();
      if (!userPreferences) {
        console.warn("useUserProfile: no user preferences found, skipping preferences fetch");
        return;
      }
      setPreferencesData({
        termsAcceptedDate: userPreferences.accepted_tc || null,
        language: userPreferences.language || null,
      });
    } catch (error) {
      console.error("Error reading preferences data:", error);
      setErrors((prev) => ({ ...prev, preferences: error as Error }));
    } finally {
      setIsLoadingPreferences(false);
    }
  }, []);

  // Effect 3+4 combined: fetch profile (personal data + programme skills) AND experiences in parallel.
  // Merging them avoids a double-fetch: previously Effect 4 had [programmeSkills] as a dep,
  // causing it to run once on mount (programmeSkills=[]) then again after Effect 3 set them.
  useEffect(() => {
    const fetchProfileAndSkills = async () => {
      const user = authenticationStateService.getInstance().getUser();
      if (!user?.id) {
        console.warn("useUserProfile: no authenticated user, skipping profile + skills fetch");
        setIsLoadingProfile(false);
        setIsLoadingSkills(false);
        return;
      }

      setIsLoadingProfile(true);
      setIsLoadingSkills(true);
      setErrors((prev) => ({ ...prev, profile: null, skills: null }));

      // Fetch both in parallel — neither depends on the other
      const [profileResult, skillsResult] = await Promise.allSettled([
        UserMeService.getInstance().getProfile(),
        fetchSkills(),
      ]);

      // Handle profile result
      if (profileResult.status === "fulfilled") {
        const profileResponse = profileResult.value;
        const data = profileResponse.personal_data;
        const firstName = data?.first_name;
        const lastName = data?.last_name;
        const name = firstName && lastName ? `${firstName} ${lastName}` : firstName || lastName || null;

        setPersonalData({
          name,
          location: data?.province ?? null,
          school: data?.institution_name ?? null,
          program: data?.programme_name ?? null,
          year: data?.school_year ?? null,
        });
        setProgrammeSkills(profileResponse.programme_skills);

        // Education Skills should be only programme skills from profile data.
        const resolvedProgrammeSkills = profileResponse.programme_skills;
        const programmeSkillObjects: Skill[] = resolvedProgrammeSkills.map((label, i) => ({
          UUID: `programme-skill-${i}`,
          preferredLabel: label,
          altLabels: [],
          description: "",
          orderIndex: i,
        }));
        setEducationSkills(programmeSkillObjects);

        if (skillsResult.status === "fulfilled") {
          setSkills(skillsResult.value.workSkills);
          setTotalExperiences(skillsResult.value.totalExperiences ?? 0);
          setExploredExperiences(skillsResult.value.exploredExperiences ?? 0);
          setExperiences(skillsResult.value.experiences ?? []);
        }
      } else {
        const error = profileResult.reason as any;
        // 404 = user hasn't set up their profile yet — not worth surfacing
        if (error?.statusCode === 404) {
          console.log("Personal data not found (404) — user may not have set up their profile yet");
        } else {
          console.error("Error fetching user profile:", error);
          setErrors((prev) => ({ ...prev, profile: error as Error }));
        }

        // Skills still usable without programme skills
        if (skillsResult.status === "fulfilled") {
          setSkills(skillsResult.value.workSkills);
          setTotalExperiences(skillsResult.value.totalExperiences ?? 0);
          setExploredExperiences(skillsResult.value.exploredExperiences ?? 0);
          setExperiences(skillsResult.value.experiences ?? []);
          setEducationSkills([]);
        }
      }

      // Handle skills error separately if profile succeeded but skills failed
      if (profileResult.status === "fulfilled" && skillsResult.status === "rejected") {
        console.error("Error fetching skills:", skillsResult.reason);
        setErrors((prev) => ({ ...prev, skills: skillsResult.reason as Error }));
      }

      // Heal-on-read: if any session has experiences still in LINKING_RANKING, link them in the
      // background and refresh only skills once done (without flashing isLoadingProfile).
      // Skip sessions already being linked or the active session while on /chat (handled by Chat).
      if (skillsResult.status === "fulfilled") {
        const activeSessionId = UserPreferencesStateService.getInstance().getActiveSessionId();
        const isOnChatPage =
          typeof window !== "undefined" &&
          getHashRoutePath(window.location.hash) === routerPaths.SKILLS_INTERESTS.toLowerCase();
        const pendingBySession = skillsResult.value.pendingSkillLinkingBySession ?? {};
        const pendingEntries = (skillsResult.value.sessionsPendingSkillLinking ?? [])
          .filter((sessionId) => {
            if (isSessionLinkingSkills(sessionId)) return false;
            if (isOnChatPage && sessionId === activeSessionId) return false;
            return true;
          })
          .map((sessionId) => {
            const pendingUuids = pendingBySession[sessionId] ?? [];
            const healKey = `${sessionId}:${[...pendingUuids].sort().join(",")}`;
            return { sessionId, healKey };
          })
          .filter(({ healKey }) => !healedSessionKeysRef.current.has(healKey));

        if (pendingEntries.length > 0) {
          pendingEntries.forEach(({ healKey }) => healedSessionKeysRef.current.add(healKey));
          void (async () => {
            const results = await Promise.allSettled(
              pendingEntries.map(async ({ sessionId }) => {
                const release = markSessionLinkingSkills(sessionId);
                try {
                  return await ExperienceService.getInstance().linkSkills(sessionId);
                } finally {
                  release();
                }
              })
            );
            results.forEach((result, index) => {
              // LinkSkillsResponse reports completed / in_progress / failed, so clear the key and let a
              // later refresh retry anything still pending. The refresh below does not re-run this effect,
              // so this cannot loop.
              healedSessionKeysRef.current.delete(pendingEntries[index].healKey);
              if (result.status === "rejected") {
                console.error(
                  `Failed to link pending skills for session ${pendingEntries[index].sessionId}:`,
                  result.reason
                );
              } else if (result.value.status === "failed") {
                console.error(
                  `Failed to link pending skills for session ${pendingEntries[index].sessionId}:`,
                  result.value
                );
              }
            });
            const shouldRefreshSkills = results.some(
              (result) =>
                result.status === "fulfilled" && (result.value.status === "completed" || result.value.linked_count > 0)
            );
            if (shouldRefreshSkills && isMountedRef.current) {
              await refreshSkillsOnly();
            }
          })();
        }
      }

      setIsLoadingProfile(false);
      setIsLoadingSkills(false);
    };

    fetchProfileAndSkills();
  }, [profileRefreshVersion, reconnectVersion, refreshSkillsOnly]);

  const fetchProgress = useCallback(async (opts: { setLoading: boolean } = { setLoading: true }) => {
    if (!authenticationStateService.getInstance().getUser()) {
      console.warn("useUserProfile: no authenticated user, skipping progress fetch");
      if (opts.setLoading) {
        setIsLoadingModules(false);
        setIsLoadingCareerExplorer(false);
      }
      return;
    }
    if (opts.setLoading) {
      setIsLoadingModules(true);
      setIsLoadingCareerExplorer(true);
      setErrors((prev) => ({ ...prev, modules: null, careerExplorer: null }));
    }
    try {
      const sessionId = UserPreferencesStateService.getInstance().getActiveSessionId();

      const progressResponse = await UserMeService.getInstance().getProgress(sessionId);
      setSkillsInterestsProgress(progressResponse.skills_interests_progress);
      setModules(progressResponse.career_readiness_modules);
      setCareerExplorerSectors(progressResponse.sector_engagement);

      // Fetch the conversation phase from chat history for profile strength (non-fatal if missing).
      let currentPhase: CurrentPhase | null = null;
      if (sessionId != null) {
        try {
          const history = await ChatService.getInstance().getChatHistory(sessionId);
          currentPhase = history.current_phase ?? null;
        } catch (error) {
          console.warn("Failed to fetch chat history for profile strength", error);
        }
      }
      setConversationPhase(currentPhase);
    } catch (error) {
      console.error("Error fetching user progress:", error);
      if (opts.setLoading) {
        setErrors((prev) => ({ ...prev, modules: error as Error, careerExplorer: error as Error }));
      }
    } finally {
      if (opts.setLoading) {
        setIsLoadingModules(false);
        setIsLoadingCareerExplorer(false);
      }
    }
  }, []);

  // Effect 5: GET /users/me/progress — chat progress % + modules + sector engagement (3 old calls → 1)
  // reconnectVersion triggers a re-fetch when the app comes back online
  useEffect(() => {
    fetchProgress({ setLoading: true });
  }, [fetchProgress, reconnectVersion]);

  const refreshModules = useCallback(() => {
    fetchProgress({ setLoading: false });
  }, [fetchProgress]);

  // Combine all data into a single profile object
  const profileData: UserProfileData = {
    email: securityData.email,
    termsAcceptedDate: preferencesData.termsAcceptedDate,
    language: preferencesData.language,
    name: personalData.name,
    location: personalData.location,
    school: personalData.school,
    program: personalData.program,
    year: personalData.year,
    skills,
    educationSkills,
    programmeSkills,
    totalExperiences,
    exploredExperiences,
    experiences,
    modules,
    skillsInterestsProgress,
    conversationPhase,
    careerExplorerSectors,
  };

  const isLoading =
    isLoadingSecurity ||
    isLoadingPreferences ||
    isLoadingProfile ||
    isLoadingSkills ||
    isLoadingModules ||
    isLoadingCareerExplorer;

  return {
    profileData,
    refreshProfileData,
    isLoading,
    isLoadingSecurity,
    isLoadingPreferences,
    isLoadingProfile,
    isLoadingSkills,
    isLoadingModules,
    isLoadingCareerExplorer,
    errors,
    refreshModules,
  };
};
