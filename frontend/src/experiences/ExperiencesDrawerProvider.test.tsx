// mute the console
import "src/_test_utilities/consoleMock";

import React from "react";
import { act, render } from "src/_test_utilities/test-utils";
import {
  ExperiencesDrawerContextType,
  ExperiencesDrawerProvider,
  useExperiencesDrawer,
} from "src/experiences/ExperiencesDrawerProvider";
import ExperienceService from "src/experiences/experienceService/experienceService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import ChatService from "src/chat/ChatService/ChatService";
import { Experience } from "src/experiences/experienceService/experiences.types";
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
});
