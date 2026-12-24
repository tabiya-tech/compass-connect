import "src/_test_utilities/consoleMock";
import "src/_test_utilities/envServiceMock";

import { act, renderHook, waitFor } from "src/_test_utilities/test-utils";
import { useUserProfile } from "./useUserProfile";
import UserMeService from "src/userMe/UserMeService";
import ChatService from "src/chat/ChatService/ChatService";
import ExperienceService from "src/experiences/experienceService/experienceService";
import { fetchSkills } from "./utils/fetchSkills";
import type { ModuleSummary } from "src/careerReadiness/types";
import { ConversationPhase } from "src/chat/chatProgressbar/types";

// Mock all external dependencies
jest.mock("src/userMe/UserMeService");
jest.mock("src/chat/ChatService/ChatService");
jest.mock("src/auth/services/AuthenticationState.service", () => ({
  __esModule: true,
  default: { getInstance: jest.fn(() => ({ getUser: jest.fn(() => ({ id: "user-1", email: "test@test.com" })) })) },
}));
jest.mock("src/userPreferences/UserPreferencesStateService", () => ({
  __esModule: true,
  default: {
    getInstance: jest.fn(() => ({
      getUserPreferences: jest.fn(() => ({ accepted_tc: null, language: "en" })),
      getActiveSessionId: jest.fn(() => 123),
    })),
  },
}));
jest.mock("./utils/fetchSkills", () => ({
  fetchSkills: jest.fn(() =>
    Promise.resolve({
      workSkills: [],
      educationSkills: [],
      totalExperiences: 3,
      exploredExperiences: 1,
      experiences: [{ UUID: "exp-1" }, { UUID: "exp-2" }, { UUID: "exp-3" }],
    })
  ),
}));

const mockModules: ModuleSummary[] = [
  {
    id: "m1",
    title: "Module 1",
    description: "",
    icon: "",
    status: "COMPLETED",
    sort_order: 1,
    input_placeholder: "",
    active_conversation_id: null,
    topics: [],
  },
  {
    id: "m2",
    title: "Module 2",
    description: "",
    icon: "",
    status: "IN_PROGRESS",
    sort_order: 2,
    input_placeholder: "",
    active_conversation_id: "conv-123",
    topics: [],
  },
];

const mockProfileResponse = {
  personal_data: null,
  programme_skills: [],
};

const mockConversationPhase = {
  percentage: 33,
  phase: ConversationPhase.COLLECT_EXPERIENCES,
  current: 2,
  total: 2,
};

const mockChatHistoryResponse = {
  messages: [],
  conversation_completed: false,
  conversation_conducted_at: null,
  experiences_explored: 0,
  current_phase: mockConversationPhase,
};

const mockProgressResponse = {
  skills_interests_progress: 0,
  career_readiness_modules: mockModules,
  sector_engagement: [],
};

describe("useUserProfile", () => {
  let mockGetProfile: jest.Mock;
  let mockGetProgress: jest.Mock;
  let mockGetChatHistory: jest.Mock;

  beforeEach(() => {
    jest.clearAllMocks();
    mockGetProfile = jest.fn(() => Promise.resolve(mockProfileResponse));
    mockGetProgress = jest.fn(() => Promise.resolve(mockProgressResponse));
    mockGetChatHistory = jest.fn(() => Promise.resolve(mockChatHistoryResponse));

    (UserMeService.getInstance as jest.Mock).mockReturnValue({
      getProfile: mockGetProfile,
      getProgress: mockGetProgress,
    });
    (ChatService.getInstance as jest.Mock).mockReturnValue({
      getChatHistory: mockGetChatHistory,
    });
  });

  test("should fetch and return module statuses from UserMeService.getProgress", async () => {
    // WHEN the hook is rendered
    const { result } = renderHook(() => useUserProfile());

    // THEN eventually modules are populated from the API
    await waitFor(() => {
      expect(result.current.isLoadingModules).toBe(false);
    });

    expect(result.current.profileData.modules).toEqual(mockModules);
  });

  test("should populate the conversation phase from the chat history", async () => {
    // WHEN the hook is rendered
    const { result } = renderHook(() => useUserProfile());

    // THEN eventually the conversation phase is populated from the chat history of the active session
    await waitFor(() => {
      expect(result.current.isLoadingModules).toBe(false);
    });

    expect(mockGetChatHistory).toHaveBeenCalledWith(123);
    expect(result.current.profileData.conversationPhase).toEqual(mockConversationPhase);
  });

  test("should leave the conversation phase null when the chat history fetch fails", async () => {
    // GIVEN the chat history fetch fails
    mockGetChatHistory.mockRejectedValue(new Error("Network error"));

    // WHEN the hook is rendered
    const { result } = renderHook(() => useUserProfile());

    // THEN the rest of the progress data still loads and the phase stays null
    await waitFor(() => {
      expect(result.current.isLoadingModules).toBe(false);
    });

    expect(result.current.profileData.conversationPhase).toBeNull();
    expect(result.current.profileData.modules).toEqual(mockModules);
    expect(result.current.errors.modules).toBeNull();
  });

  test("should populate experiences from fetchSkills", async () => {
    // WHEN the hook is rendered
    const { result } = renderHook(() => useUserProfile());

    // THEN eventually the experiences are populated from fetchSkills
    await waitFor(() => {
      expect(result.current.isLoadingSkills).toBe(false);
    });

    expect(result.current.profileData.totalExperiences).toBe(3);
    expect(result.current.profileData.exploredExperiences).toBe(1);
    expect(result.current.profileData.experiences).toHaveLength(3);
  });

  test("should set modules error when progress API call fails", async () => {
    // GIVEN the service throws
    (UserMeService.getInstance as jest.Mock).mockReturnValue({
      getProfile: jest.fn(() => Promise.resolve(mockProfileResponse)),
      getProgress: jest.fn(() => Promise.reject(new Error("Network error"))),
    });

    // WHEN the hook is rendered
    const { result } = renderHook(() => useUserProfile());

    // THEN modules error is set and modules remain empty
    await waitFor(() => {
      expect(result.current.isLoadingModules).toBe(false);
    });

    expect(result.current.errors.modules).toBeInstanceOf(Error);
    expect(result.current.profileData.modules).toEqual([]);
  });

  test("should populate personal data from UserMeService.getProfile", async () => {
    // GIVEN the profile endpoint returns data
    (UserMeService.getInstance as jest.Mock).mockReturnValue({
      getProfile: jest.fn(() =>
        Promise.resolve({
          personal_data: {
            first_name: "Bupe",
            last_name: "Phiri",
            province: "Lusaka",
            institution_name: "UNZA",
            programme_name: "ICT",
            school_year: "Year 2",
          },
          programme_skills: ["JavaScript", "Python"],
        })
      ),
      getProgress: jest.fn(() => Promise.resolve(mockProgressResponse)),
    });

    const { result } = renderHook(() => useUserProfile());

    await waitFor(() => {
      expect(result.current.isLoadingProfile).toBe(false);
    });

    expect(result.current.profileData.name).toBe("Bupe Phiri");
    expect(result.current.profileData.location).toBe("Lusaka");
    expect(result.current.profileData.school).toBe("UNZA");
    expect(result.current.profileData.programmeSkills).toEqual(["JavaScript", "Python"]);
  });

  test("should heal pending LINKING_RANKING sessions in the background and refresh only skills without looping", async () => {
    // GIVEN fetchSkills initially reports session 123 has experiences pending skill linking
    const mockFetchSkills = fetchSkills as jest.Mock;
    mockFetchSkills
      .mockResolvedValueOnce({
        workSkills: [],
        educationSkills: [],
        totalExperiences: 1,
        exploredExperiences: 0,
        experiences: [{ UUID: "exp-1" }],
        sessionsPendingSkillLinking: [123],
        pendingSkillLinkingBySession: { 123: ["exp-1"] },
      })
      .mockResolvedValue({
        workSkills: [{ UUID: "skill-1", preferredLabel: "Baking", description: "", altLabels: [], orderIndex: 0 }],
        educationSkills: [],
        totalExperiences: 1,
        exploredExperiences: 1,
        experiences: [{ UUID: "exp-1" }],
        sessionsPendingSkillLinking: [123],
        pendingSkillLinkingBySession: { 123: ["exp-1"] },
      });
    const linkSkillsSpy = jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(undefined);
    const getProfileMock = UserMeService.getInstance().getProfile as jest.Mock;

    // WHEN the hook is rendered
    const { result } = renderHook(() => useUserProfile());

    // THEN linkSkills is called once for session 123 and profile skills are refreshed
    await waitFor(() => {
      expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
    });
    expect(linkSkillsSpy).toHaveBeenCalledWith(123);

    await waitFor(() => {
      expect(result.current.profileData.skills).toHaveLength(1);
    });
    expect(result.current.profileData.skills[0].preferredLabel).toBe("Baking");
    // AND getProfile is NOT called a second time (only skills were refreshed, no full profile reload flash)
    expect(getProfileMock).toHaveBeenCalledTimes(1);
    // AND even though the refreshed fetchSkills still reported the same pending experience, linkSkills is not called again
    expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
  });

  test("should log error without refreshing skills when heal fails and allow retry on subsequent refresh", async () => {
    // GIVEN fetchSkills reports session 123 has exp-1 pending skill linking
    const mockFetchSkills = fetchSkills as jest.Mock;
    mockFetchSkills
      .mockResolvedValueOnce({
        workSkills: [],
        educationSkills: [],
        totalExperiences: 1,
        exploredExperiences: 0,
        experiences: [{ UUID: "exp-1" }],
        sessionsPendingSkillLinking: [123],
        pendingSkillLinkingBySession: { 123: ["exp-1"] },
      })
      .mockResolvedValueOnce({
        workSkills: [],
        educationSkills: [],
        totalExperiences: 1,
        exploredExperiences: 0,
        experiences: [{ UUID: "exp-1" }],
        sessionsPendingSkillLinking: [123],
        pendingSkillLinkingBySession: { 123: ["exp-1"] },
      })
      .mockResolvedValue({
        workSkills: [{ UUID: "skill-1", preferredLabel: "Sewing", description: "", altLabels: [], orderIndex: 0 }],
        educationSkills: [],
        totalExperiences: 1,
        exploredExperiences: 1,
        experiences: [{ UUID: "exp-1" }],
        sessionsPendingSkillLinking: [],
        pendingSkillLinkingBySession: {},
      });
    const givenError = new Error("network error");
    const linkSkillsSpy = jest
      .spyOn(ExperienceService.getInstance(), "linkSkills")
      .mockRejectedValueOnce(givenError)
      .mockResolvedValueOnce(undefined);

    // WHEN the hook is rendered and the first heal attempt rejects
    const { result } = renderHook(() => useUserProfile());

    // THEN the error is logged and fetchSkills is not called a second time for the failed heal
    await waitFor(() => {
      expect(console.error).toHaveBeenCalledWith("Failed to link pending skills for session 123:", givenError);
    });
    expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
    expect(mockFetchSkills).toHaveBeenCalledTimes(1);

    // WHEN profile data is refreshed again
    act(() => {
      result.current.refreshProfileData();
    });

    // THEN the failed session key was cleared so healing retries and refreshes skills on success
    await waitFor(() => {
      expect(linkSkillsSpy).toHaveBeenCalledTimes(2);
    });
    await waitFor(() => {
      expect(result.current.profileData.skills).toHaveLength(1);
    });
    expect(result.current.profileData.skills[0].preferredLabel).toBe("Sewing");
  });

  test("should heal newly pending experiences in the same session when pending UUIDs change", async () => {
    // GIVEN session 123 first has exp-1 pending, then later has exp-2 pending
    const mockFetchSkills = fetchSkills as jest.Mock;
    mockFetchSkills
      .mockResolvedValueOnce({
        workSkills: [],
        educationSkills: [],
        totalExperiences: 1,
        exploredExperiences: 0,
        experiences: [{ UUID: "exp-1" }],
        sessionsPendingSkillLinking: [123],
        pendingSkillLinkingBySession: { 123: ["exp-1"] },
      })
      .mockResolvedValueOnce({
        workSkills: [{ UUID: "skill-1", preferredLabel: "Baking", description: "", altLabels: [], orderIndex: 0 }],
        educationSkills: [],
        totalExperiences: 1,
        exploredExperiences: 1,
        experiences: [{ UUID: "exp-1" }],
        sessionsPendingSkillLinking: [],
        pendingSkillLinkingBySession: {},
      })
      .mockResolvedValueOnce({
        workSkills: [{ UUID: "skill-1", preferredLabel: "Baking", description: "", altLabels: [], orderIndex: 0 }],
        educationSkills: [],
        totalExperiences: 2,
        exploredExperiences: 1,
        experiences: [{ UUID: "exp-1" }, { UUID: "exp-2" }],
        sessionsPendingSkillLinking: [123],
        pendingSkillLinkingBySession: { 123: ["exp-2"] },
      })
      .mockResolvedValue({
        workSkills: [
          { UUID: "skill-1", preferredLabel: "Baking", description: "", altLabels: [], orderIndex: 0 },
          { UUID: "skill-2", preferredLabel: "Cooking", description: "", altLabels: [], orderIndex: 1 },
        ],
        educationSkills: [],
        totalExperiences: 2,
        exploredExperiences: 2,
        experiences: [{ UUID: "exp-1" }, { UUID: "exp-2" }],
        sessionsPendingSkillLinking: [],
        pendingSkillLinkingBySession: {},
      });
    const linkSkillsSpy = jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(undefined);

    // WHEN the hook renders and heals exp-1
    const { result } = renderHook(() => useUserProfile());
    await waitFor(() => {
      expect(linkSkillsSpy).toHaveBeenCalledTimes(1);
    });
    await waitFor(() => {
      expect(result.current.profileData.skills).toHaveLength(1);
    });

    // AND a later refresh finds exp-2 pending in the same session 123
    act(() => {
      result.current.refreshProfileData();
    });

    // THEN linkSkills is called again for session 123 and the new skills are loaded
    await waitFor(() => {
      expect(linkSkillsSpy).toHaveBeenCalledTimes(2);
    });
    await waitFor(() => {
      expect(result.current.profileData.skills).toHaveLength(2);
    });
  });

  test("should heal the same experiences again on a later refresh when they are still pending after a successful request", async () => {
    // GIVEN exp-1 is still pending after the first heal, and linked after the second one
    const givenPendingSkills = {
      workSkills: [],
      educationSkills: [],
      totalExperiences: 1,
      exploredExperiences: 0,
      experiences: [{ UUID: "exp-1" }],
      sessionsPendingSkillLinking: [123],
      pendingSkillLinkingBySession: { 123: ["exp-1"] },
    };
    const mockFetchSkills = fetchSkills as jest.Mock;
    mockFetchSkills
      .mockResolvedValueOnce(givenPendingSkills)
      .mockResolvedValueOnce(givenPendingSkills)
      .mockResolvedValueOnce(givenPendingSkills)
      .mockResolvedValue({
        ...givenPendingSkills,
        workSkills: [{ UUID: "skill-1", preferredLabel: "Baking", description: "", altLabels: [], orderIndex: 0 }],
        exploredExperiences: 1,
        sessionsPendingSkillLinking: [],
        pendingSkillLinkingBySession: {},
      });
    // AND the link request always succeeds
    const linkSkillsSpy = jest.spyOn(ExperienceService.getInstance(), "linkSkills").mockResolvedValue(undefined);

    // WHEN the hook is rendered and the first heal is done
    const { result } = renderHook(() => useUserProfile());
    await waitFor(() => expect(mockFetchSkills).toHaveBeenCalledTimes(2));
    // THEN expect no other attempt before the next refresh
    expect(linkSkillsSpy).toHaveBeenCalledTimes(1);

    // WHEN the profile is refreshed
    act(() => {
      result.current.refreshProfileData();
    });

    // THEN expect the experiences to be healed again and the skills to be loaded
    await waitFor(() => expect(result.current.profileData.skills).toHaveLength(1));
    expect(linkSkillsSpy).toHaveBeenCalledTimes(2);
  });
});
