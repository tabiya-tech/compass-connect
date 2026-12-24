import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import { UserPreference } from "src/userPreferences/UserPreferencesService/userPreferences.types";
import ExperienceService from "src/experiences/experienceService/experienceService";
import { DiveInPhase, Experience, Skill } from "src/experiences/experienceService/experiences.types";

export interface FetchSkillsResult {
  workSkills: Skill[];
  educationSkills: Skill[];
  totalExperiences: number;
  exploredExperiences: number;
  experiences: Experience[];
  sessionsPendingSkillLinking: number[];
  pendingSkillLinkingBySession?: Record<number, string[]>;
}

const aggregateTopSkills = (experiences: Experience[]): Skill[] => {
  const skillsMap = new Map<string, Skill>();

  experiences.forEach((experience) => {
    experience.top_skills.forEach((skill) => {
      if (!skillsMap.has(skill.UUID)) {
        skillsMap.set(skill.UUID, skill);
      }
    });
  });

  return Array.from(skillsMap.values());
};

export async function fetchSkills(): Promise<FetchSkillsResult> {
  const userPreferences: UserPreference | null = UserPreferencesStateService.getInstance().getUserPreferences();
  const sessions = userPreferences?.sessions || [];

  if (sessions.length === 0) {
    return {
      workSkills: [],
      educationSkills: [],
      totalExperiences: 0,
      exploredExperiences: 0,
      experiences: [],
      sessionsPendingSkillLinking: [],
      pendingSkillLinkingBySession: {},
    };
  }

  // Fetch experiences for all sessions in parallel
  const sessionResults = await Promise.all(
    sessions.map(async (sessionId) => {
      try {
        const sessionExperiences = await ExperienceService.getInstance().getExperiences(sessionId);
        return { sessionId, experiences: sessionExperiences };
      } catch (error) {
        console.error(`Failed to fetch experiences for session ${sessionId}:`, error);
        return { sessionId, experiences: [] as Experience[] };
      }
    })
  );

  const pendingSkillLinkingBySession: Record<number, string[]> = {};
  const sessionsPendingSkillLinking: number[] = [];
  sessionResults.forEach(({ sessionId, experiences }) => {
    const pendingUuids = experiences
      .filter((experience) => experience.exploration_phase === DiveInPhase.LINKING_RANKING)
      .map((experience) => experience.UUID);
    if (pendingUuids.length > 0) {
      sessionsPendingSkillLinking.push(sessionId);
      pendingSkillLinkingBySession[sessionId] = pendingUuids;
    }
  });

  // Flatten all experiences into a single array
  const allExperiences = sessionResults.flatMap(({ experiences }) => experiences);
  const totalExperiences = allExperiences.length;
  const exploredExperiences = allExperiences.filter((exp) => exp.top_skills.length > 0).length;

  return {
    // Work & Other Skills should only show top skills.
    workSkills: aggregateTopSkills(allExperiences),
    educationSkills: [],
    totalExperiences,
    exploredExperiences,
    experiences: allExperiences,
    sessionsPendingSkillLinking,
    pendingSkillLinkingBySession,
  };
}
