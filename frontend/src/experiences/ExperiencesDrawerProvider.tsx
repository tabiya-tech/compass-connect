import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import ExperiencesDrawer from "src/experiences/experiencesDrawer/ExperiencesDrawer";
import ExperienceService from "src/experiences/experienceService/experienceService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import { DiveInPhase, Experience } from "src/experiences/experienceService/experiences.types";
import { useSnackbar } from "src/theme/SnackbarProvider/SnackbarProvider";
import { useTranslation } from "react-i18next";
import { ChatError } from "src/error/commonErrors";
import ChatService from "src/chat/ChatService/ChatService";

export const LINK_SKILLS_POLL_INTERVAL_MS = 3000;
// 45 * 3000ms = 135s, covering the backend LINKING_LEASE_SECONDS = 120 TTL with a 15s buffer.
export const MAX_LINK_SKILLS_IN_PROGRESS_POLLS = 45;

const hasPendingSkillLinking = (experiences: Experience[]): boolean =>
  experiences.some((experience) => experience.exploration_phase === DiveInPhase.LINKING_RANKING);

// Tracks active skill-linking requests per session (reference-counted) so the provider and
// background heal-on-read hooks (e.g. useUserProfile) avoid firing duplicate concurrent requests.
const activeLinkingSessions = new Map<number, number>();

/**
 * Increments the active skill-linking reference count for `sessionId` and returns
 * an idempotent release function that decrements it at most once.
 */
export const markSessionLinkingSkills = (sessionId: number): (() => void) => {
  activeLinkingSessions.set(sessionId, (activeLinkingSessions.get(sessionId) ?? 0) + 1);
  let released = false;
  return () => {
    if (released) return;
    released = true;
    const nextCount = (activeLinkingSessions.get(sessionId) ?? 1) - 1;
    if (nextCount <= 0) {
      activeLinkingSessions.delete(sessionId);
    } else {
      activeLinkingSessions.set(sessionId, nextCount);
    }
  };
};

export const isSessionLinkingSkills = (sessionId: number): boolean => (activeLinkingSessions.get(sessionId) ?? 0) > 0;

type SessionSkillsLinkedListener = (sessionId: number) => void;
const sessionSkillsLinkedListeners = new Set<SessionSkillsLinkedListener>();

export const subscribeSessionSkillsLinked = (listener: SessionSkillsLinkedListener): (() => void) => {
  sessionSkillsLinkedListeners.add(listener);
  return () => {
    sessionSkillsLinkedListeners.delete(listener);
  };
};

const notifySessionSkillsLinked = (sessionId: number): void => {
  sessionSkillsLinkedListeners.forEach((listener) => {
    try {
      listener(sessionId);
    } catch (error) {
      console.error("Session skills-linked listener failed:", error);
    }
  });
};

export interface LinkPendingSkillsOptions {
  onSuccess?: () => void;
  // The user asked for it, so experiences that used up their automatic attempts are linked again too
  isUserRetry?: boolean;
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
        if (!hasPendingSkillLinking(data)) {
          setLinkingSkillsFailed(false);
        }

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
  const nextSessionToLinkRef = useRef<({ sessionId: number } & LinkPendingSkillsOptions) | null>(null);
  const sessionEpochRef = useRef(0);
  const activeSessionIdRef = useRef<number | null>(null);
  const isMountedRef = useRef(true);
  const cancelPendingPollRef = useRef<(() => void) | null>(null);

  useEffect(() => {
    isMountedRef.current = true;
    return () => {
      isMountedRef.current = false;
      cancelPendingPollRef.current?.();
    };
  }, []);

  const resetLinkingSkillsState = useCallback((newActiveSessionId?: number | null) => {
    sessionEpochRef.current += 1;
    latestFetchRef.current += 1;
    activeSessionIdRef.current = newActiveSessionId ?? null;
    nextSessionToLinkRef.current = null;
    cancelPendingPollRef.current?.();
    setIsLoading(false);
    setLinkingSkillsFailed(false);
  }, []);

  const linkPendingSkills = useCallback(
    (sessionId: number, options?: LinkPendingSkillsOptions) => {
      nextSessionToLinkRef.current = { sessionId, ...options };
      if (isLinkingSkillsRef.current) return;
      isLinkingSkillsRef.current = true;
      setIsLinkingSkills(true);
      setLinkingSkillsFailed(false);

      const waitForNextPoll = () =>
        new Promise<boolean>((resolve) => {
          const timeoutId = setTimeout(() => {
            cancelPendingPollRef.current = null;
            resolve(true);
          }, LINK_SKILLS_POLL_INTERVAL_MS);
          cancelPendingPollRef.current = () => {
            clearTimeout(timeoutId);
            cancelPendingPollRef.current = null;
            resolve(false);
          };
        });

      const linkUntilNothingIsPending = async () => {
        try {
          while (nextSessionToLinkRef.current !== null && isMountedRef.current) {
            const { sessionId: sessionToLink, onSuccess, isUserRetry = false } = nextSessionToLinkRef.current;
            nextSessionToLinkRef.current = null;
            const epochAtStart = sessionEpochRef.current;
            const releaseSessionLinking = markSessionLinkingSkills(sessionToLink);

            const isStaleSession = () => {
              if (sessionEpochRef.current !== epochAtStart) return true;
              if (activeSessionIdRef.current !== null && activeSessionIdRef.current !== sessionToLink) return true;
              const currentPrefSessionId = UserPreferencesStateService.getInstance().getActiveSessionId();
              if (currentPrefSessionId !== null && currentPrefSessionId !== sessionToLink) return true;
              return false;
            };

            try {
              let pollCount = 0;
              while (!isStaleSession() && isMountedRef.current) {
                // Only the first request is the user's retry: the polls after it must not start more attempts
                const linkResult = await ExperienceService.getInstance().linkSkills(sessionToLink, {
                  retryExhausted: isUserRetry && pollCount === 0,
                });
                if (isStaleSession() || !isMountedRef.current) break;

                const isIdleInProgress = linkResult.status === "in_progress" && linkResult.linked_count === 0;
                if (!isIdleInProgress) {
                  const refreshedExperiences = await fetchExperiencesInternal(sessionToLink);
                  if (isStaleSession() || !isMountedRef.current) break;

                  if (refreshedExperiences === null) {
                    setLinkingSkillsFailed(true);
                    break;
                  }

                  if (!hasPendingSkillLinking(refreshedExperiences)) {
                    setLinkingSkillsFailed(false);
                    notifySessionSkillsLinked(sessionToLink);
                    onSuccess?.();
                    break;
                  }
                }

                if (linkResult.status === "in_progress" && pollCount < MAX_LINK_SKILLS_IN_PROGRESS_POLLS) {
                  pollCount += 1;
                  setLinkingSkillsFailed(false);
                  if (!(await waitForNextPoll())) break;
                  continue;
                }

                setLinkingSkillsFailed(true);
                break;
              }
            } catch (error) {
              // The next turn or retry links them instead
              console.error(new ChatError("Failed to link the skills of the experiences:", error));
              if (!isStaleSession() && isMountedRef.current) {
                setLinkingSkillsFailed(true);
              }
            } finally {
              releaseSessionLinking();
            }
          }
        } finally {
          isLinkingSkillsRef.current = false;
          if (isMountedRef.current) {
            setIsLinkingSkills(false);
          }
        }
      };

      void linkUntilNothingIsPending();
    },
    [fetchExperiencesInternal]
  );

  const retryLinkPendingSkills = useCallback(() => {
    const sessionId = activeSessionIdRef.current ?? UserPreferencesStateService.getInstance().getActiveSessionId();
    if (sessionId !== null) {
      linkPendingSkills(sessionId, { isUserRetry: true });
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
      !isSessionLinkingSkills(sessionId) &&
      !drawerHealAttemptedRef.current &&
      hasPendingSkillLinking(experiences)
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
