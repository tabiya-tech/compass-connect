import "src/_test_utilities/consoleMock";
import "src/_test_utilities/envServiceMock";

import { renderHook, waitFor } from "src/_test_utilities/test-utils";
import { useABTestArm } from "src/abTesting/useABTestArm";
import ABTestingService from "src/abTesting/ABTestingService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import { ABTestAssignments } from "src/abTesting/types";

const GIVEN_KEY = "compass_experience";
const GIVEN_FALLBACK = "CLASSIC";
const GIVEN_SESSION_ID = 42;

function givenAssignments(assignments: ABTestAssignments): jest.SpyInstance {
  jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(GIVEN_SESSION_ID);
  const getAssignments = jest.fn().mockResolvedValue(assignments);
  jest.spyOn(ABTestingService, "getInstance").mockReturnValue({ getAssignments } as unknown as ABTestingService);
  return getAssignments;
}

describe("useABTestArm", () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  test("should give the user's arm for the active session", async () => {
    // GIVEN the user is assigned a arm
    const givenArm = "grid_s3_b_d3";
    const getAssignments = givenAssignments({ [GIVEN_KEY]: { arm: givenArm, in_ab_test: true } });

    // WHEN the hook is used
    const { result } = renderHook(() => useABTestArm(GIVEN_KEY, GIVEN_FALLBACK));

    // THEN it gives the fallback while loading
    expect(result.current).toEqual({ arm: GIVEN_FALLBACK, isLoading: true });
    // AND then the user's arm
    await waitFor(() => expect(result.current).toEqual({ arm: givenArm, isLoading: false }));
    // AND it asked for the active session
    expect(getAssignments).toHaveBeenCalledWith(GIVEN_SESSION_ID);
  });

  test("should not show the previous arm while the arm for new inputs loads", async () => {
    // GIVEN the user's arm of one A/B test is loaded
    jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(GIVEN_SESSION_ID);
    let resolveSecondRequest: (assignments: ABTestAssignments) => void = () => {};
    const getAssignments = jest
      .fn()
      .mockResolvedValueOnce({ [GIVEN_KEY]: { arm: "grid_s3_b_d3", in_ab_test: true } })
      .mockReturnValueOnce(new Promise((resolve) => (resolveSecondRequest = resolve)));
    jest.spyOn(ABTestingService, "getInstance").mockReturnValue({ getAssignments } as unknown as ABTestingService);
    let abTestKey = GIVEN_KEY;
    const { result, rerender } = renderHook(() => useABTestArm(abTestKey, GIVEN_FALLBACK));
    await waitFor(() => expect(result.current).toEqual({ arm: "grid_s3_b_d3", isLoading: false }));

    // WHEN the hook is asked for another A/B test, whose request is still pending
    const givenOtherKey = "other_ab_test";
    abTestKey = givenOtherKey;
    rerender();

    // THEN it gives the loading fallback, not the previous A/B test's arm
    expect(result.current).toEqual({ arm: GIVEN_FALLBACK, isLoading: true });

    // AND WHEN the request resolves
    const givenOtherArm = "ARM_B";
    resolveSecondRequest({ [givenOtherKey]: { arm: givenOtherArm, in_ab_test: true } });

    // THEN it gives the other A/B test's arm
    await waitFor(() => expect(result.current).toEqual({ arm: givenOtherArm, isLoading: false }));
  });

  test("should give the fallback when the A/B test is not configured", async () => {
    // GIVEN the user has no assignment in the A/B test (not configured, or the request failed)
    givenAssignments({});

    // WHEN the hook is used
    const { result } = renderHook(() => useABTestArm(GIVEN_KEY, GIVEN_FALLBACK));

    // THEN it gives the fallback
    await waitFor(() => expect(result.current).toEqual({ arm: GIVEN_FALLBACK, isLoading: false }));
  });
});
