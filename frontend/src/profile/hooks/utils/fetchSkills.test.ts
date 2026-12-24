// mute the console
import "src/_test_utilities/consoleMock";

import { fetchSkills } from "./fetchSkills";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import ExperienceService from "src/experiences/experienceService/experienceService";
import { DiveInPhase, Experience, WorkType } from "src/experiences/experienceService/experiences.types";

describe("fetchSkills", () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test("should return sessionsPendingSkillLinking for sessions containing LINKING_RANKING experiences", async () => {
    // GIVEN a user with two sessions
    jest.spyOn(UserPreferencesStateService.getInstance(), "getUserPreferences").mockReturnValue({
      sessions: [101, 202],
    } as never);
    const givenProcessedExperience: Experience = {
      UUID: "exp-1",
      experience_title: "Cashier",
      company: "Shop",
      location: "Lusaka",
      timeline: { start: "2020", end: "2021" },
      work_type: WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
      top_skills: [{ UUID: "s-1", preferredLabel: "Cash handling", description: "", altLabels: [], orderIndex: 0 }],
      remaining_skills: [],
      summary: null,
      exploration_phase: DiveInPhase.PROCESSED,
    };
    const givenLinkingExperience: Experience = {
      UUID: "exp-2",
      experience_title: "Baker",
      company: "Bakery",
      location: "Lusaka",
      timeline: { start: "2021", end: "2022" },
      work_type: WorkType.FORMAL_SECTOR_WAGED_EMPLOYMENT,
      top_skills: [],
      remaining_skills: [],
      summary: null,
      exploration_phase: DiveInPhase.LINKING_RANKING,
    };
    jest
      .spyOn(ExperienceService.getInstance(), "getExperiences")
      .mockResolvedValueOnce([givenProcessedExperience])
      .mockResolvedValueOnce([givenLinkingExperience]);

    // WHEN fetchSkills is called
    const actualResult = await fetchSkills();

    // THEN session 202 is reported as pending skill linking and skills are aggregated from processed experiences
    expect(actualResult.sessionsPendingSkillLinking).toEqual([202]);
    expect(actualResult.pendingSkillLinkingBySession).toEqual({ 202: ["exp-2"] });
    expect(actualResult.workSkills).toHaveLength(1);
    expect(actualResult.totalExperiences).toBe(2);
    expect(actualResult.exploredExperiences).toBe(1);
  });
});
