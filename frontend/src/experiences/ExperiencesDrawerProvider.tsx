import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import ExperiencesDrawer from "src/experiences/experiencesDrawer/ExperiencesDrawer";
import ExperienceService from "src/experiences/experienceService/experienceService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import { DiveInPhase, Experience } from "src/experiences/experienceService/experiences.types";
import { useSnackbar } from "src/theme/SnackbarProvider/SnackbarProvider";
import { useTranslation } from "react-i18next";
import { ChatError } from "src/error/commonErrors";
import ChatService from "src/chat/ChatService/ChatService";

// Tracks sessions whose skills are currently being linked by the provider so background
// heal-on-read hooks (e.g. useUserProfile) avoid firing a duplicate concurrent request.
const activeLinkingSessions = new Set<number>();

export const isSessionLinkingSkills = (sessionId: number): boolean => activeLinkingSessions.has(sessionId);

export interface LinkPendingSkillsOptions {
  onSuccess?: () => void;
}

export interface ExperiencesDrawerContextType {
  openExperiencesDrawer: () => Promise<void>;
  closeExperiencesDrawer: () => void;
  isDrawerOpen: boolean;
  experiences: Experience[];
  conversationConductedAt: string | null;
  setConversationConductedAt: (value: string | null) => void;
  fetchExperiences: () => Promise<void>;
  isLinkingSkills: boolean;
  linkingSkillsFailed: boolean;
  linkPendingSkills: (sessionId: number, options?: LinkPendingSkillsOptions) => void;
  retryLinkPendingSkills: () => void;
  resetLinkingSkillsState: (newActiveSessionId?: number | null) => void;
}

export const defaultExperiencesDrawerContext: ExperiencesDrawerContextType = {
  openExperiencesDrawer: () => Promise.resolve(),
  closeExperiencesDrawer: () => {},
  isDrawerOpen: false,
  experiences: [],
  conversationConductedAt: null,
  setConversationConductedAt: () => {},
  fetchExperiences: () => Promise.resolve(),
  isLinkingSkills: false,
  linkingSkillsFailed: false,
  linkPendingSkills: () => {},
  retryLinkPendingSkills: () => {},
  resetLinkingSkillsState: () => {},
};

export const ExperiencesDrawerContext = createContext<ExperiencesDrawerContextType>(defaultExperiencesDrawerContext);

export const ExperiencesDrawerProvider: React.FC<React.PropsWithChildren> = ({ children }) => {
  const { enqueueSnackbar } = useSnackbar();
  const { t } = useTranslation();
  const [isDrawerOpen, setIsDrawerOpen] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const [experiences, setExperiences] = useState<Experience[]>([]);
  const [conversationConductedAt, setConversationConductedAt] = useState<string | null>(null);
  const [isLinkingSkills, setIsLinkingSkills] = useState(false);
  const [linkingSkillsFailed, setLinkingSkillsFailed] = useState(false);

  // Fetches can overlap, e.g. the one on load and the one after skills are linked. Only the latest one may
  // write, or an older response that arrives late would hide newer experiences.
  // An older one still returns its experiences to its caller. null means that the request failed.
  const latestFetchRef = useRef(0);
  const fetchExperiencesInternal = useCallback(
    async (sessionIdOverride?: number): Promise<Experience[] | null> => {
      const activeSessionId = sessionIdOverride ?? UserPreferencesStateService.getInstance().getActiveSessionId();
      if (!activeSessionId) {
        throw new ChatError("Session id is not available");
      }
      const thisFetch = ++latestFetchRef.current;
      const isLatest = () => thisFetch === latestFetchRef.current;
      setIsLoading(true);
      try {
        const experienceService = ExperienceService.getInstance();
        const data = await experienceService.getExperiences(activeSessionId);
        if (!isLatest()) return data;
        setExperiences(data);

        try {
          const history = await ChatService.getInstance().getChatHistory(activeSessionId);
          if (isLatest()) setConversationConductedAt(history.conversation_conducted_at ?? null);
        } catch {
          if (isLatest()) setConversationConductedAt(null);
        }
        return data;
      } catch (error) {
        console.error(new ChatError("Failed to retrieve experiences", error));
        if (isLatest()) enqueueSnackbar(t("chat.chat.notifications.experiencesFetchFailed"), { variant: "error" });
        return null;
      } finally {
        if (isLatest()) setIsLoading(false);
      }
    },
    [enqueueSnackbar, t]
  );

  const fetchExperiences = useCallback(async () => {
    await fetchExperiencesInternal();
  }, [fetchExperiencesInternal]);

  // One request at a time. The backend links the experiences pending when a request starts, so a turn that
  // leaves more while one runs gets a follow-up request once it is done, rather than being dropped. The
  // follow-up is for the session that asked last, which is another one if the profile was rebuilt meanwhile.
  const isLinkingSkillsRef = useRef(false);
  const nextSessionToLinkRef = useRef<{ sessionId: number; onSuccess?: () => void } | null>(null);
  const sessionEpochRef = useRef(0);
  const activeSessionIdRef = useRef<number | null>(null);

  const resetLinkingSkillsState = useCallback((newActiveSessionId?: number | null) => {
    sessionEpochRef.current += 1;
    activeSessionIdRef.current = newActiveSessionId ?? null;
    nextSessionToLinkRef.current = null;
    setLinkingSkillsFailed(false);
  }, []);

  const linkPendingSkills = useCallback(
    (sessionId: number, options?: LinkPendingSkillsOptions) => {
      nextSessionToLinkRef.current = { sessionId, onSuccess: options?.onSuccess };
      if (isLinkingSkillsRef.current) return;
      isLinkingSkillsRef.current = true;
      setIsLinkingSkills(true);
      setLinkingSkillsFailed(false);

      const linkUntilNothingIsPending = async () => {
        try {
          while (nextSessionToLinkRef.current !== null) {
            const { sessionId: sessionToLink, onSuccess } = nextSessionToLinkRef.current;
            nextSessionToLinkRef.current = null;
            const epochAtStart = sessionEpochRef.current;
            activeLinkingSessions.add(sessionToLink);

            const isStaleSession = () => {
              if (sessionEpochRef.current !== epochAtStart) return true;
              if (activeSessionIdRef.current !== null && activeSessionIdRef.current !== sessionToLink) return true;
              const currentPrefSessionId = UserPreferencesStateService.getInstance().getActiveSessionId();
              if (currentPrefSessionId !== null && currentPrefSessionId !== sessionToLink) return true;
              return false;
            };

            try {
              await ExperienceService.getInstance().linkSkills(sessionToLink);
              if (isStaleSession()) continue;

              const refreshedExperiences = await fetchExperiencesInternal(sessionToLink);
              if (isStaleSession()) continue;

              // POST /experiences/link-skills returns 204 even when an LLM linker call fails,
              // leaving the experience in LINKING_RANKING. Only a refresh that succeeds and shows none left
              // confirms the linking. Anything else is a failure, so the user can retry.
              const isLinkingConfirmed =
                refreshedExperiences !== null &&
                !refreshedExperiences.some(
                  (experience) => experience.exploration_phase === DiveInPhase.LINKING_RANKING
                );
              setLinkingSkillsFailed(!isLinkingConfirmed);
              if (isLinkingConfirmed) onSuccess?.();
            } catch (error) {
              // The next turn or retry links them instead
              console.error(new ChatError("Failed to link the skills of the experiences:", error));
              if (!isStaleSession()) {
                setLinkingSkillsFailed(true);
              }
            } finally {
              activeLinkingSessions.delete(sessionToLink);
            }
          }
        } finally {
          isLinkingSkillsRef.current = false;
          setIsLinkingSkills(false);
        }
      };

      void linkUntilNothingIsPending();
    },
    [fetchExperiencesInternal]
  );

  const retryLinkPendingSkills = useCallback(() => {
    const sessionId = activeSessionIdRef.current ?? UserPreferencesStateService.getInstance().getActiveSessionId();
    if (sessionId !== null) {
      linkPendingSkills(sessionId);
    }
  }, [linkPendingSkills]);

  // Heal-on-open from any page (NavBar, ProfileCard, HomeSidebar, or Chat):
  // when the drawer is open and experiences contain LINKING_RANKING, trigger linking at most
  // once per open cycle so it never loops while open, and reset when closed so reopening retries cleanly.
  const drawerHealAttemptedRef = useRef(false);
  useEffect(() => {
    if (!isDrawerOpen) {
      drawerHealAttemptedRef.current = false;
      return;
    }
    const sessionId = activeSessionIdRef.current ?? UserPreferencesStateService.getInstance().getActiveSessionId();
    if (
      sessionId !== null &&
      !isLinkingSkillsRef.current &&
      !drawerHealAttemptedRef.current &&
      experiences.some((experience) => experience.exploration_phase === DiveInPhase.LINKING_RANKING)
    ) {
      drawerHealAttemptedRef.current = true;
      linkPendingSkills(sessionId);
    }
  }, [isDrawerOpen, experiences, linkPendingSkills]);

  const openExperiencesDrawer = useCallback(async () => {
    setIsDrawerOpen(true);
    await fetchExperiences();
  }, [fetchExperiences]);

  const closeExperiencesDrawer = useCallback(() => {
    setIsDrawerOpen(false);
  }, []);

  const contextValue: ExperiencesDrawerContextType = useMemo(
    () => ({
      openExperiencesDrawer,
      closeExperiencesDrawer,
      isDrawerOpen,
      experiences,
      conversationConductedAt,
      setConversationConductedAt,
      fetchExperiences,
      isLinkingSkills,
      linkingSkillsFailed,
      linkPendingSkills,
      retryLinkPendingSkills,
      resetLinkingSkillsState,
    }),
    [
      openExperiencesDrawer,
      closeExperiencesDrawer,
      isDrawerOpen,
      experiences,
      conversationConductedAt,
      fetchExperiences,
      isLinkingSkills,
      linkingSkillsFailed,
      linkPendingSkills,
      retryLinkPendingSkills,
      resetLinkingSkillsState,
    ]
  );

  return (
    <ExperiencesDrawerContext.Provider value={contextValue}>
      {children}
      <ExperiencesDrawer
        isOpen={isDrawerOpen}
        notifyOnClose={() => closeExperiencesDrawer()}
        isLoading={isLoading}
        experiences={experiences}
        conversationConductedAt={conversationConductedAt}
        onExperiencesUpdated={fetchExperiences}
        isLinkingSkills={isLinkingSkills}
        linkingSkillsFailed={linkingSkillsFailed}
        onRetryLinkSkills={retryLinkPendingSkills}
      />
    </ExperiencesDrawerContext.Provider>
  );
};

export const useExperiencesDrawer = (): ExperiencesDrawerContextType => {
  return useContext(ExperiencesDrawerContext);
};
