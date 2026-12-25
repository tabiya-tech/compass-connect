// mute the console
import "src/_test_utilities/consoleMock";

import React from "react";
import { act, render, waitFor } from "src/_test_utilities/test-utils";
import {
  ExperiencesDrawerContextType,
  ExperiencesDrawerProvider,
  isSessionLinkingSkills,
  LINK_SKILLS_POLL_INTERVAL_MS,
  markSessionLinkingSkills,
  MAX_LINK_SKILLS_IN_PROGRESS_POLLS,
  subscribeSessionSkillsLinked,
  useExperiencesDrawer,
} from "src/experiences/ExperiencesDrawerProvider";
import ExperiencesDrawer from "src/experiences/experiencesDrawer/ExperiencesDrawer";
import ExperienceService from "src/experiences/experienceService/experienceService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import ChatService from "src/chat/ChatService/ChatService";
import { DiveInPhase, Experience, LinkSkillsResponse } from "src/experiences/experienceService/experiences.types";
import { mockExperiences } from "src/experiences/experienceService/_test_utilities/mockExperiencesResponses";

// The drawer itself is not under test
jest.mock("src/experiences/experiencesDrawer/ExperiencesDrawer", () => {
  return {
    __esModule: true,
    default: jest.fn(() => null),
  };
});

const completedLinkResponse: LinkSkillsResponse = {
  status: "completed",
  linked_count: 1,
  in_progress_count: 0,
  failed_count: 0,
};

const inProgressLinkResponse: LinkSkillsResponse = {
  status: "in_progress",
  linked_count: 0,
  in_progress_count: 1,
  failed_count: 0,
};

const failedLinkResponse: LinkSkillsResponse = {
  status: "failed",
  linked_count: 0,
  in_progress_count: 0,
  failed_count: 1,
};

describe("ExperiencesDrawerProvider", () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test("should keep the experiences of the latest fetch when an older one resolves after it", async () => {
    // GIVEN an active session
    const givenSessionId = 123;
    jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(givenSessionId);
    jest.spyOn(ChatService.getInstance(), "getChatHistory").mockResolvedValue({
      messages: [],
      conversation_completed: false,
      conversation_conducted_at: null,
      experiences_explored: 0,
      current_phase: { percentage: 0, phase: "INTRO", current: null, total: null },
    } as never);
    // AND two fetches of the experiences, whose responses the test resolves in any order
    const givenOlderExperiences: Experience[] = mockExperiences.slice(0, 1);
    const givenNewerExperiences: Experience[] = mockExperiences.slice(0, 2);
    const resolvers: Array<(experiences: Experience[]) => void> = [];
    jest
      .spyOn(ExperienceService.getInstance(), "getExperiences")
      .mockImplementation(() => new Promise<Experience[]>((resolve) => resolvers.push(resolve)));
    // AND a component that reads the provider
    let actualContext!: ExperiencesDrawerContextType;
    const Consumer = () => {
      actualContext = useExperiencesDrawer();
      return null;
    };
    render(
      <ExperiencesDrawerProvider>
        <Consumer />
      </ExperiencesDrawerProvider>
    );

    // WHEN the experiences are fetched twice, with the second fetch answering first
    let olderFetch!: Promise<void>;
    let newerFetch!: Promise<void>;
    act(() => {
      olderFetch = actualContext.fetchExperiences();
    });
    act(() => {
      newerFetch = actualContext.fetchExperiences();
    });
    await act(async () => {
      resolvers[1](givenNewerExperiences);
      await newerFetch;
    });
    await act(async () => {
      resolvers[0](givenOlderExperiences);
      await olderFetch;
    });

    // THEN expect the experiences of the second fetch to be kept
    expect(actualContext.experiences).toEqual(givenNewerExperiences);
    // AND expect no errors or warnings to have occurred
    expect(console.error).not.toHaveBeenCalled();
    expect(console.warn).not.toHaveBeenCalled();
  });

  test("should heal pending LINKING_RANKING experiences when opened from any page without looping and retry on reopen", async () => {
    // GIVEN an active session with an experience still in LINKING_RANKING
    const givenSessionId = 456;
    jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(givenSessionId);
    jest.spyOn(ChatService.getInstance(), "getChatHistory").mockResolvedValue({
      messages: [],
      conversation_completed: true,
      conversation_conducted_at: null,
      experiences_explored: 1,
      current_phase: { percentage: 100, phase: "ENDED", current: null, total: null },
    } as never);
    const givenLinkingExperience: Experience = {
      ...mockExperiences[0],
      exploration_phase: DiveInPhase.LINKING_RANKING,
      top_skills: [],
    };
    const givenProcessedExperience: Experience = {
      ...mockExperiences[0],
      exploration_phase: DiveInPhase.PROCESSED,
    };
    // First open: initial fetch + post-link refresh both still return LINKING_RANKING (simulating partial failure).
    // Second open: initial fetch returns LINKING_RANKING, post-link refresh returns PROCESSED.
    jest
      .spyOn(ExperienceService.getInstance(), "getExperiences")
      .mockResolvedValueOnce([givenLinkingExperience])
      .mockResolvedValueOnce([givenLinkingExperience])
      .mockResolvedValueOnce([givenLinkingExperience])
      .mockResolvedValueOnce([givenProcessedExperience]);
    const linkSkillsSpy = jest
      .spyOn(ExperienceService.getInstance(), "linkSkills")
      .mockResolvedValue(completedLinkResponse);

    let actualContext!: ExperiencesDrawerContextType;
    const Consumer = () => {
      actualContext = useExperiencesDrawer();
      return null;
    };
    render(
      <ExperiencesDrawerProvider>
        <Consumer />
      </ExperiencesDrawerProvider>
    );

    // WHEN the drawer is opened
    await act(async () => {
      await actualContext.openExperiencesDrawer();
    });

    // THEN linkSkills is triggered once and linkingSkillsFailed becomes true because the experience stayed LINKING_RANKING
    await waitFor(() => {
      expect(actualContext.linkingSkillsFailed).toBe(true);
    });
    expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
    expect(actualContext.isLinkingSkills).toBe(false);
    expect(ExperiencesDrawer).toHaveBeenLastCalledWith(
      expect.objectContaining({
        isLinkingSkills: false,
        linkingSkillsFailed: true,
        onRetryLinkSkills: expect.any(Function),
      }),
      {}
    );

    // AND it does not loop while the drawer stays open
    expect(linkSkillsSpy).toHaveBeenCalledTimes(1);

    // WHEN the drawer is closed and reopened
    act(() => {
      actualContext.closeExperiencesDrawer();
    });
    await act(async () => {
      await actualContext.openExperiencesDrawer();
    });

    // THEN linkSkills is retried and succeeds once the experience is PROCESSED
    await waitFor(() => {
      expect(actualContext.linkingSkillsFailed).toBe(false);
    });
    expect(linkSkillsSpy).toHaveBeenCalledTimes(2);
    expect(actualContext.isLinkingSkills).toBe(false);
  });

  test("should not fire a duplicate linkSkills call on open when another caller already marked the session as linking", async () => {
    // GIVEN an active session with a LINKING_RANKING experience
    const givenSessionId = 457;
    jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(givenSessionId);
    jest.spyOn(ChatService.getInstance(), "getChatHistory").mockResolvedValue({
      messages: [],
      conversation_completed: true,
      conversation_conducted_at: null,
      experiences_explored: 1,
      current_phase: { percentage: 100, phase: "ENDED", current: null, total: null },
    } as never);
    const givenLinkingExperience: Experience = {
      ...mockExperiences[0],
      exploration_phase: DiveInPhase.LINKING_RANKING,
      top_skills: [],
    };
    jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenLinkingExperience]);
    const linkSkillsSpy = jest
      .spyOn(ExperienceService.getInstance(), "linkSkills")
      .mockResolvedValue(completedLinkResponse);
    // AND another caller (e.g. useUserProfile) is already linking this session
    const releaseExternalLinking = markSessionLinkingSkills(givenSessionId);

    let actualContext!: ExperiencesDrawerContextType;
    const Consumer = () => {
      actualContext = useExperiencesDrawer();
      return null;
    };
    render(
      <ExperiencesDrawerProvider>
        <Consumer />
      </ExperiencesDrawerProvider>
    );

    try {
      // WHEN the drawer is opened
      await act(async () => {
        await actualContext.openExperiencesDrawer();
      });

      // THEN the drawer heal-on-open does not fire a duplicate linkSkills call
      expect(linkSkillsSpy).not.toHaveBeenCalled();
    } finally {
      releaseExternalLinking();
    }
  });

  test("should reference-count overlapping markSessionLinkingSkills calls and make release idempotent", () => {
    // GIVEN a session with no active linking calls
    const givenSessionId = 999;
    expect(isSessionLinkingSkills(givenSessionId)).toBe(false);

    // WHEN two overlapping callers mark the session as linking
    const releaseFirst = markSessionLinkingSkills(givenSessionId);
    const releaseSecond = markSessionLinkingSkills(givenSessionId);
    try {
      expect(isSessionLinkingSkills(givenSessionId)).toBe(true);

      // AND the first caller releases twice
      releaseFirst();
      releaseFirst();

      // THEN the session stays active until the second caller releases
      expect(isSessionLinkingSkills(givenSessionId)).toBe(true);

      // WHEN the second caller releases
      releaseSecond();

      // THEN the session is no longer active
      expect(isSessionLinkingSkills(givenSessionId)).toBe(false);
    } finally {
      releaseFirst();
      releaseSecond();
    }
  });

  describe("confirming that the skills were linked", () => {
    const givenSessionId = 789;
    const givenProcessedExperience: Experience = { ...mockExperiences[0], exploration_phase: DiveInPhase.PROCESSED };

    const renderProvider = () => {
      jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(givenSessionId);
      jest.spyOn(ChatService.getInstance(), "getChatHistory").mockResolvedValue({
        messages: [],
        conversation_completed: true,
        conversation_conducted_at: null,
        experiences_explored: 1,
        current_phase: { percentage: 100, phase: "ENDED", current: null, total: null },
      } as never);
      const context = {} as { current: ExperiencesDrawerContextType };
      const Consumer = () => {
        context.current = useExperiencesDrawer();
        return null;
      };
      const { unmount } = render(
        <ExperiencesDrawerProvider>
          <Consumer />
        </ExperiencesDrawerProvider>
      );
      return { context, unmount };
    };

    test("should report a failure when the refresh after linking fails, and recover on retry", async () => {
      // GIVEN the link request succeeds
      const linkSkillsSpy = jest
        .spyOn(ExperienceService.getInstance(), "linkSkills")
        .mockResolvedValue(completedLinkResponse);
      // AND the refresh after it fails the first time only
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockRejectedValueOnce(new Error("network error"))
        .mockResolvedValue([givenProcessedExperience]);
      const view = renderProvider();
      const givenOnSuccess = jest.fn();

      // WHEN the pending skills are linked
      act(() => view.context.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess }));

      // THEN expect the linking to be reported as failed
      await waitFor(() => expect(view.context.current.linkingSkillsFailed).toBe(true));
      // AND expect onSuccess not to be called
      expect(givenOnSuccess).not.toHaveBeenCalled();

      // WHEN the user retries
      act(() => view.context.current.retryLinkPendingSkills());

      // THEN expect the failure to be cleared
      await waitFor(() => expect(view.context.current.experiences).toEqual([givenProcessedExperience]));
      await waitFor(() => expect(view.context.current.isLinkingSkills).toBe(false));
      expect(view.context.current.linkingSkillsFailed).toBe(false);
      expect(linkSkillsSpy).toHaveBeenCalledTimes(2);
    });

    test("should not report a failure when a newer fetch replaces the refresh after linking", async () => {
      // GIVEN the link request succeeds
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(completedLinkResponse);
      // AND fetches whose responses the test resolves
      const resolvers: Array<(experiences: Experience[]) => void> = [];
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockImplementation(() => new Promise<Experience[]>((resolve) => resolvers.push(resolve)));
      const view = renderProvider();
      const givenOnSuccess = jest.fn();
      // AND the refresh after linking is still running
      act(() => view.context.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess }));
      await waitFor(() => expect(resolvers).toHaveLength(1));

      // WHEN another fetch starts, and both then answer that nothing is pending
      let newerFetch!: Promise<void>;
      act(() => {
        newerFetch = view.context.current.fetchExperiences();
      });
      await act(async () => {
        resolvers[0]([givenProcessedExperience]);
        resolvers[1]([givenProcessedExperience]);
        await newerFetch;
      });

      // THEN expect the linking to be confirmed
      await waitFor(() => expect(givenOnSuccess).toHaveBeenCalledTimes(1));
      expect(view.context.current.linkingSkillsFailed).toBe(false);
      expect(console.error).not.toHaveBeenCalled();
    });

    test("should clear linkingSkillsFailed when a subsequent fetchExperiences returns all PROCESSED experiences", async () => {
      // GIVEN an experience that fails linking initially
      const givenLinkingExperience: Experience = {
        ...mockExperiences[0],
        exploration_phase: DiveInPhase.LINKING_RANKING,
        top_skills: [],
      };
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(failedLinkResponse);
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockResolvedValueOnce([givenLinkingExperience])
        .mockResolvedValueOnce([givenProcessedExperience]);
      const view = renderProvider();

      // WHEN linking runs and reports failure
      act(() => view.context.current.linkPendingSkills(givenSessionId));
      await waitFor(() => expect(view.context.current.linkingSkillsFailed).toBe(true));

      // AND a subsequent fetchExperiences confirms all experiences are PROCESSED
      await act(async () => {
        await view.context.current.fetchExperiences();
      });

      // THEN linkingSkillsFailed is cleared back to false
      expect(view.context.current.linkingSkillsFailed).toBe(false);
      expect(view.context.current.experiences).toEqual([givenProcessedExperience]);
    });

    test("should keep linkingSkillsFailed true when a subsequent fetchExperiences still returns LINKING_RANKING experiences", async () => {
      // GIVEN an experience that fails linking initially
      const givenLinkingExperience: Experience = {
        ...mockExperiences[0],
        exploration_phase: DiveInPhase.LINKING_RANKING,
        top_skills: [],
      };
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(failedLinkResponse);
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockResolvedValueOnce([givenLinkingExperience])
        .mockResolvedValueOnce([givenLinkingExperience]);
      const view = renderProvider();

      // WHEN linking runs and reports failure
      act(() => view.context.current.linkPendingSkills(givenSessionId));
      await waitFor(() => expect(view.context.current.linkingSkillsFailed).toBe(true));

      // AND a subsequent fetchExperiences still returns a LINKING_RANKING experience
      await act(async () => {
        await view.context.current.fetchExperiences();
      });

      // THEN linkingSkillsFailed remains true
      expect(view.context.current.linkingSkillsFailed).toBe(true);
      expect(view.context.current.experiences).toEqual([givenLinkingExperience]);
    });

    test("should keep linkingSkillsFailed true when a subsequent fetchExperiences rejects", async () => {
      // GIVEN an experience that fails linking initially
      const givenLinkingExperience: Experience = {
        ...mockExperiences[0],
        exploration_phase: DiveInPhase.LINKING_RANKING,
        top_skills: [],
      };
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(failedLinkResponse);
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockResolvedValueOnce([givenLinkingExperience])
        .mockRejectedValueOnce(new Error("network error"));
      const view = renderProvider();

      // WHEN linking runs and reports failure
      act(() => view.context.current.linkPendingSkills(givenSessionId));
      await waitFor(() => expect(view.context.current.linkingSkillsFailed).toBe(true));

      // AND a subsequent fetchExperiences rejects
      await act(async () => {
        await view.context.current.fetchExperiences();
      });

      // THEN linkingSkillsFailed remains true
      expect(view.context.current.linkingSkillsFailed).toBe(true);
      expect(view.context.current.experiences).toEqual([givenLinkingExperience]);
    });

    test("should notify subscribeSessionSkillsLinked listeners with sessionId when linking completes and stop after unsubscribe", async () => {
      // GIVEN a subscribed listener and another listener that unsubscribes before completion
      const activeListener = jest.fn();
      const unsubscribedListener = jest.fn();
      const unsubscribeActive = subscribeSessionSkillsLinked(activeListener);
      const unsubscribeOther = subscribeSessionSkillsLinked(unsubscribedListener);
      unsubscribeOther();

      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(completedLinkResponse);
      jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenProcessedExperience]);
      const view = renderProvider();

      try {
        // WHEN linking completes
        act(() => view.context.current.linkPendingSkills(givenSessionId));
        await waitFor(() => expect(activeListener).toHaveBeenCalledTimes(1));

        // THEN only the active listener is notified with the sessionId
        expect(activeListener).toHaveBeenCalledWith(givenSessionId);
        expect(unsubscribedListener).not.toHaveBeenCalled();

        // WHEN the active listener unsubscribes and linking completes again
        unsubscribeActive();
        act(() => view.context.current.linkPendingSkills(givenSessionId));
        await waitFor(() => expect(view.context.current.isLinkingSkills).toBe(false));

        // THEN it is not notified again
        expect(activeListener).toHaveBeenCalledTimes(1);
      } finally {
        unsubscribeActive();
        unsubscribeOther();
      }
    });

    test("should not notify subscribeSessionSkillsLinked listeners when linking fails", async () => {
      // GIVEN a subscribed listener
      const listener = jest.fn();
      const unsubscribe = subscribeSessionSkillsLinked(listener);
      const givenLinkingExperience: Experience = {
        ...mockExperiences[0],
        exploration_phase: DiveInPhase.LINKING_RANKING,
        top_skills: [],
      };
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(failedLinkResponse);
      jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenLinkingExperience]);
      const view = renderProvider();

      try {
        // WHEN linking fails
        act(() => view.context.current.linkPendingSkills(givenSessionId));
        await waitFor(() => expect(view.context.current.linkingSkillsFailed).toBe(true));

        // THEN the listener is not notified
        expect(listener).not.toHaveBeenCalled();
      } finally {
        unsubscribe();
      }
    });

    test("should not notify subscribeSessionSkillsLinked listeners when the session becomes stale before linking completes", async () => {
      // GIVEN a subscribed listener and a deferred refresh after linkSkills succeeds
      const listener = jest.fn();
      const unsubscribe = subscribeSessionSkillsLinked(listener);
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(completedLinkResponse);
      let resolveRefresh!: (experiences: Experience[]) => void;
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockImplementationOnce(() => new Promise<Experience[]>((resolve) => (resolveRefresh = resolve)));
      const view = renderProvider();

      try {
        // WHEN linking starts and the session is reset before getExperiences resolves
        act(() => view.context.current.linkPendingSkills(givenSessionId));
        await waitFor(() => expect(resolveRefresh).toBeDefined());
        act(() => view.context.current.resetLinkingSkillsState(givenSessionId + 1));

        await act(async () => {
          resolveRefresh([givenProcessedExperience]);
        });
        await waitFor(() => expect(view.context.current.isLinkingSkills).toBe(false));

        // THEN the listener is not notified for the stale session
        expect(listener).not.toHaveBeenCalled();
      } finally {
        unsubscribe();
      }
    });

    test("should isolate a throwing subscribeSessionSkillsLinked listener without failing linking or skipping onSuccess and other listeners", async () => {
      // GIVEN a throwing listener and a healthy listener
      const throwingListener = jest.fn(() => {
        throw new Error("subscriber boom");
      });
      const healthyListener = jest.fn();
      const unsubscribeThrowing = subscribeSessionSkillsLinked(throwingListener);
      const unsubscribeHealthy = subscribeSessionSkillsLinked(healthyListener);
      const givenOnSuccess = jest.fn();
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(completedLinkResponse);
      jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenProcessedExperience]);
      const view = renderProvider();

      try {
        // WHEN linking completes
        act(() => view.context.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess }));
        await waitFor(() => expect(view.context.current.isLinkingSkills).toBe(false));

        // THEN linking stays succeeded, onSuccess and the healthy listener still run, and the error is logged
        expect(view.context.current.linkingSkillsFailed).toBe(false);
        expect(throwingListener).toHaveBeenCalledWith(givenSessionId);
        expect(healthyListener).toHaveBeenCalledWith(givenSessionId);
        expect(givenOnSuccess).toHaveBeenCalledTimes(1);
        expect(console.error).toHaveBeenCalledWith("Session skills-linked listener failed:", expect.any(Error));
      } finally {
        unsubscribeThrowing();
        unsubscribeHealthy();
      }
    });

    test("should not let a stale pre-reset fetch overwrite experiences or clear linkingSkillsFailed for the new session", async () => {
      // GIVEN session A has a getExperiences fetch in flight
      let resolveStaleFetch!: (experiences: Experience[]) => void;
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockImplementationOnce(() => new Promise<Experience[]>((resolve) => (resolveStaleFetch = resolve)));
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockRejectedValueOnce(new Error("session B failed"));
      const view = renderProvider();
      let staleFetch!: Promise<void>;
      act(() => {
        staleFetch = view.context.current.fetchExperiences();
      });

      // WHEN resetLinkingSkillsState switches to session B and session B's linkSkills fails
      const givenSessionB = givenSessionId + 1;
      jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(givenSessionB);
      act(() => {
        view.context.current.resetLinkingSkillsState(givenSessionB);
      });
      act(() => {
        view.context.current.linkPendingSkills(givenSessionB);
      });
      await waitFor(() => expect(view.context.current.linkingSkillsFailed).toBe(true));

      // AND session A's stale fetch subsequently resolves with PROCESSED experiences
      await act(async () => {
        resolveStaleFetch([givenProcessedExperience]);
        await staleFetch;
      });

      // THEN session B's linkingSkillsFailed remains true and session A's experiences do not overwrite state
      expect(view.context.current.linkingSkillsFailed).toBe(true);
      expect(view.context.current.experiences).toEqual([]);
    });

    describe("polling while backend reports in_progress", () => {
      const givenLinkingExperience: Experience = {
        ...mockExperiences[0],
        exploration_phase: DiveInPhase.LINKING_RANKING,
        top_skills: [],
      };

      const flushAsync = async () => {
        for (let i = 0; i < 6; i += 1) {
          await Promise.resolve();
        }
      };

      beforeEach(() => {
        jest.useFakeTimers();
      });

      afterEach(() => {
        jest.useRealTimers();
      });

      test("should stay linking without failing while in_progress, skip idle refreshes, poll again, and succeed once completed", async () => {
        // GIVEN another worker holds the lease on the first pass (linked_count: 0) and linking completes on the second pass
        const linkSkillsSpy = jest
          .spyOn(ExperienceService.getInstance(), "linkSkills")
          .mockResolvedValueOnce(inProgressLinkResponse)
          .mockResolvedValueOnce(completedLinkResponse);
        const getExperiencesSpy = jest
          .spyOn(ExperienceService.getInstance(), "getExperiences")
          .mockResolvedValueOnce([givenProcessedExperience]);
        const view = renderProvider();
        const givenOnSuccess = jest.fn();

        // WHEN linkPendingSkills starts
        await act(async () => {
          view.context.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess });
          await flushAsync();
        });

        // THEN provider stays in linking state without marking failure and skips redundant getExperiences
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
        expect(getExperiencesSpy).not.toHaveBeenCalled();
        expect(view.context.current.isLinkingSkills).toBe(true);
        expect(view.context.current.linkingSkillsFailed).toBe(false);
        expect(givenOnSuccess).not.toHaveBeenCalled();

        // WHEN the poll interval elapses
        await act(async () => {
          jest.advanceTimersByTime(LINK_SKILLS_POLL_INTERVAL_MS);
          await flushAsync();
        });

        // THEN it polls again, fetches experiences once completed, and invokes onSuccess
        expect(linkSkillsSpy).toHaveBeenCalledTimes(2);
        expect(getExperiencesSpy).toHaveBeenCalledTimes(1);
        expect(view.context.current.isLinkingSkills).toBe(false);
        expect(view.context.current.linkingSkillsFailed).toBe(false);
        expect(givenOnSuccess).toHaveBeenCalledTimes(1);
      });

      test("should fail fast and stop polling when getExperiences rejects during in_progress with newly linked experiences", async () => {
        // GIVEN linkSkills reports in_progress with linked_count > 0 so a refresh is triggered
        const linkSkillsSpy = jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue({
          status: "in_progress",
          linked_count: 1,
          in_progress_count: 1,
          failed_count: 0,
        });
        // AND getExperiences fails
        const getExperiencesSpy = jest
          .spyOn(ExperienceService.getInstance(), "getExperiences")
          .mockRejectedValue(new Error("network error"));
        const view = renderProvider();
        const givenOnSuccess = jest.fn();

        // WHEN linkPendingSkills runs
        await act(async () => {
          view.context.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess });
          await flushAsync();
        });

        // THEN it fails fast instead of polling again
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
        expect(getExperiencesSpy).toHaveBeenCalledTimes(1);
        expect(view.context.current.isLinkingSkills).toBe(false);
        expect(view.context.current.linkingSkillsFailed).toBe(true);
        expect(givenOnSuccess).not.toHaveBeenCalled();

        // AND advancing timers triggers no further polls
        await act(async () => {
          jest.advanceTimersByTime(LINK_SKILLS_POLL_INTERVAL_MS * 3);
          await flushAsync();
        });
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
        expect(getExperiencesSpy).toHaveBeenCalledTimes(1);
      });

      test("should send only the first request of a user retry as one, and not the polls after it", async () => {
        // GIVEN an active session
        jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(givenSessionId);
        // AND linking is in progress at first, and then done
        const linkSkillsSpy = jest
          .spyOn(ExperienceService.getInstance(), "linkSkills")
          .mockResolvedValueOnce(inProgressLinkResponse)
          .mockResolvedValue(completedLinkResponse);
        jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenProcessedExperience]);
        const view = renderProvider();

        // WHEN the user retries
        await act(async () => {
          view.context.current.retryLinkPendingSkills();
          await flushAsync();
        });
        await act(async () => {
          jest.advanceTimersByTime(LINK_SKILLS_POLL_INTERVAL_MS);
          await flushAsync();
        });

        // THEN expect the poll not to start another attempt
        expect(linkSkillsSpy.mock.calls).toEqual([
          [givenSessionId, { retryExhausted: true }],
          [givenSessionId, { retryExhausted: false }],
        ]);
      });

      test("should keep polling until a 120s backend lease left by a crashed worker expires", async () => {
        // GIVEN the backend reports in_progress until the lease expires, and then links the skills
        const givenLeaseEndsAt = Date.now() + 120_000;
        jest
          .spyOn(ExperienceService.getInstance(), "linkSkills")
          .mockImplementation(async () =>
            Date.now() <= givenLeaseEndsAt ? inProgressLinkResponse : completedLinkResponse
          );
        jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenProcessedExperience]);
        const view = renderProvider();
        const givenOnSuccess = jest.fn();

        // WHEN linkPendingSkills runs past the end of the lease
        await act(async () => {
          view.context.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess });
          await flushAsync();
        });
        for (let elapsedMs = 0; elapsedMs <= 120_000; elapsedMs += LINK_SKILLS_POLL_INTERVAL_MS) {
          await act(async () => {
            jest.advanceTimersByTime(LINK_SKILLS_POLL_INTERVAL_MS);
            await flushAsync();
          });
        }

        // THEN expect the same page to pick up the retry
        expect(givenOnSuccess).toHaveBeenCalledTimes(1);
        expect(view.context.current.linkingSkillsFailed).toBe(false);
      });

      test("should transition to linkingSkillsFailed when in_progress persists past MAX_LINK_SKILLS_IN_PROGRESS_POLLS", async () => {
        // GIVEN the backend keeps returning in_progress and experiences remain LINKING_RANKING
        const linkSkillsSpy = jest
          .spyOn(ExperienceService.getInstance(), "linkSkills")
          .mockResolvedValue(inProgressLinkResponse);
        jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenLinkingExperience]);
        const view = renderProvider();
        const givenOnSuccess = jest.fn();

        // WHEN linkPendingSkills starts
        await act(async () => {
          view.context.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess });
          await flushAsync();
        });

        // AND all retry poll intervals elapse
        for (let i = 0; i < MAX_LINK_SKILLS_IN_PROGRESS_POLLS; i += 1) {
          await act(async () => {
            jest.advanceTimersByTime(LINK_SKILLS_POLL_INTERVAL_MS);
            await flushAsync();
          });
        }

        // THEN it stops polling after the cap and marks linkingSkillsFailed as true
        expect(linkSkillsSpy).toHaveBeenCalledTimes(MAX_LINK_SKILLS_IN_PROGRESS_POLLS + 1);
        expect(view.context.current.isLinkingSkills).toBe(false);
        expect(view.context.current.linkingSkillsFailed).toBe(true);
        expect(givenOnSuccess).not.toHaveBeenCalled();
      });

      test("should cancel an active poll timer cleanly on resetLinkingSkillsState without marking failure", async () => {
        // GIVEN the backend returns in_progress so the provider enters the poll sleep
        const linkSkillsSpy = jest
          .spyOn(ExperienceService.getInstance(), "linkSkills")
          .mockResolvedValue(inProgressLinkResponse);
        jest.spyOn(ExperienceService.getInstance(), "getExperiences").mockResolvedValue([givenLinkingExperience]);
        const view = renderProvider();

        await act(async () => {
          view.context.current.linkPendingSkills(givenSessionId);
          await flushAsync();
        });
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
        expect(view.context.current.isLinkingSkills).toBe(true);

        // WHEN resetLinkingSkillsState is called while sleeping between polls
        await act(async () => {
          view.context.current.resetLinkingSkillsState(givenSessionId + 1);
          await flushAsync();
        });

        // AND time advances past the poll interval
        await act(async () => {
          jest.advanceTimersByTime(LINK_SKILLS_POLL_INTERVAL_MS * 2);
          await flushAsync();
        });

        // THEN no further poll is issued and linkingSkillsFailed remains false
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
        expect(view.context.current.isLinkingSkills).toBe(false);
        expect(view.context.current.linkingSkillsFailed).toBe(false);
      });

      test("should cancel an active poll timer cleanly on unmount without retrying or leaving the session active", async () => {
        // GIVEN the backend returns in_progress so the provider enters the poll sleep
        const linkSkillsSpy = jest
          .spyOn(ExperienceService.getInstance(), "linkSkills")
          .mockResolvedValue(inProgressLinkResponse);
        const view = renderProvider();

        await act(async () => {
          view.context.current.linkPendingSkills(givenSessionId);
          await flushAsync();
        });
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
        expect(isSessionLinkingSkills(givenSessionId)).toBe(true);

        // WHEN the provider unmounts while sleeping between polls
        await act(async () => {
          view.unmount();
          await flushAsync();
        });

        // THEN the session is removed from active linking sessions and no retry occurs
        expect(isSessionLinkingSkills(givenSessionId)).toBe(false);
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);

        // AND advancing time past the poll interval triggers no further poll
        await act(async () => {
          jest.advanceTimersByTime(LINK_SKILLS_POLL_INTERVAL_MS * 2);
          await flushAsync();
        });
        expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
      });
    });
  });
});
