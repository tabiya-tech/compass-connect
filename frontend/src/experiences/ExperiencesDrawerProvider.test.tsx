// mute the console
import "src/_test_utilities/consoleMock";

import React from "react";
import { act, render, waitFor } from "src/_test_utilities/test-utils";
import {
  ExperiencesDrawerContextType,
  ExperiencesDrawerProvider,
  useExperiencesDrawer,
} from "src/experiences/ExperiencesDrawerProvider";
import ExperiencesDrawer from "src/experiences/experiencesDrawer/ExperiencesDrawer";
import ExperienceService from "src/experiences/experienceService/experienceService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import ChatService from "src/chat/ChatService/ChatService";
import { DiveInPhase, Experience } from "src/experiences/experienceService/experiences.types";
import { mockExperiences } from "src/experiences/experienceService/_test_utilities/mockExperiencesResponses";

// The drawer itself is not under test
jest.mock("src/experiences/experiencesDrawer/ExperiencesDrawer", () => {
  return {
    __esModule: true,
    default: jest.fn(() => null),
  };
});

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
    // First open: initial fetch + post-link refresh both still return LINKING_RANKING (simulating 204 partial failure).
    // Second open: initial fetch returns LINKING_RANKING, post-link refresh returns PROCESSED.
    jest
      .spyOn(ExperienceService.getInstance(), "getExperiences")
      .mockResolvedValueOnce([givenLinkingExperience])
      .mockResolvedValueOnce([givenLinkingExperience])
      .mockResolvedValueOnce([givenLinkingExperience])
      .mockResolvedValueOnce([givenProcessedExperience]);
    const linkSkillsSpy = jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(undefined);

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
      render(
        <ExperiencesDrawerProvider>
          <Consumer />
        </ExperiencesDrawerProvider>
      );
      return context;
    };

    test("should report a failure when the refresh after linking fails, and recover on retry", async () => {
      // GIVEN the link request succeeds
      const linkSkillsSpy = jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(undefined);
      // AND the refresh after it fails the first time only
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockRejectedValueOnce(new Error("network error"))
        .mockResolvedValue([givenProcessedExperience]);
      const view = renderProvider();
      const givenOnSuccess = jest.fn();

      // WHEN the pending skills are linked
      act(() => view.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess }));

      // THEN expect the linking to be reported as failed
      await waitFor(() => expect(view.current.linkingSkillsFailed).toBe(true));
      // AND expect onSuccess not to be called
      expect(givenOnSuccess).not.toHaveBeenCalled();

      // WHEN the user retries
      act(() => view.current.retryLinkPendingSkills());

      // THEN expect the failure to be cleared
      await waitFor(() => expect(view.current.experiences).toEqual([givenProcessedExperience]));
      await waitFor(() => expect(view.current.isLinkingSkills).toBe(false));
      expect(view.current.linkingSkillsFailed).toBe(false);
      expect(linkSkillsSpy).toHaveBeenCalledTimes(2);
    });

    test("should not report a failure when a newer fetch replaces the refresh after linking", async () => {
      // GIVEN the link request succeeds
      jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(undefined);
      // AND fetches whose responses the test resolves
      const resolvers: Array<(experiences: Experience[]) => void> = [];
      jest
        .spyOn(ExperienceService.getInstance(), "getExperiences")
        .mockImplementation(() => new Promise<Experience[]>((resolve) => resolvers.push(resolve)));
      const view = renderProvider();
      const givenOnSuccess = jest.fn();
      // AND the refresh after linking is still running
      act(() => view.current.linkPendingSkills(givenSessionId, { onSuccess: givenOnSuccess }));
      await waitFor(() => expect(resolvers).toHaveLength(1));

      // WHEN another fetch starts, and both then answer that nothing is pending
      let newerFetch!: Promise<void>;
      act(() => {
        newerFetch = view.current.fetchExperiences();
      });
      await act(async () => {
        resolvers[0]([givenProcessedExperience]);
        resolvers[1]([givenProcessedExperience]);
        await newerFetch;
      });

      // THEN expect the linking to be confirmed
      await waitFor(() => expect(givenOnSuccess).toHaveBeenCalledTimes(1));
      expect(view.current.linkingSkillsFailed).toBe(false);
      expect(console.error).not.toHaveBeenCalled();
    });
  });
});
