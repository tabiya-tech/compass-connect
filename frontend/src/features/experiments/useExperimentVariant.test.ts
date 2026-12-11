import "src/_test_utilities/consoleMock";
import "src/_test_utilities/envServiceMock";

import { renderHook, waitFor } from "src/_test_utilities/test-utils";
import { useExperimentVariant } from "src/features/experiments/useExperimentVariant";
import ExperimentsService from "src/features/experiments/ExperimentsService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";
import { ExperimentAssignments } from "src/features/experiments/types";

const GIVEN_KEY = "compass_experience";
const GIVEN_FALLBACK = "CLASSIC";
const GIVEN_SESSION_ID = 42;

function givenAssignments(assignments: ExperimentAssignments): jest.SpyInstance {
  jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(GIVEN_SESSION_ID);
  const getAssignments = jest.fn().mockResolvedValue(assignments);
  jest.spyOn(ExperimentsService, "getInstance").mockReturnValue({ getAssignments } as unknown as ExperimentsService);
  return getAssignments;
}

describe("useExperimentVariant", () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  test("should give the user's variant for the active session", async () => {
    // GIVEN the user is assigned a variant
    const givenVariant = "grid_s3_b_d3";
    const getAssignments = givenAssignments({ [GIVEN_KEY]: { variant: givenVariant, in_experiment: true } });

    // WHEN the hook is used
    const { result } = renderHook(() => useExperimentVariant(GIVEN_KEY, GIVEN_FALLBACK));

    // THEN it gives the fallback while loading
    expect(result.current).toEqual({ variant: GIVEN_FALLBACK, isLoading: true });
    // AND then the user's variant
    await waitFor(() => expect(result.current).toEqual({ variant: givenVariant, isLoading: false }));
    // AND it asked for the active session
    expect(getAssignments).toHaveBeenCalledWith(GIVEN_SESSION_ID);
  });

  test("should not show the previous variant while the variant for new inputs loads", async () => {
    // GIVEN the user's variant of one experiment is loaded
    jest.spyOn(UserPreferencesStateService.getInstance(), "getActiveSessionId").mockReturnValue(GIVEN_SESSION_ID);
    let resolveSecondRequest: (assignments: ExperimentAssignments) => void = () => {};
    const getAssignments = jest
      .fn()
      .mockResolvedValueOnce({ [GIVEN_KEY]: { variant: "grid_s3_b_d3", in_experiment: true } })
      .mockReturnValueOnce(new Promise((resolve) => (resolveSecondRequest = resolve)));
    jest.spyOn(ExperimentsService, "getInstance").mockReturnValue({ getAssignments } as unknown as ExperimentsService);
    let experimentKey = GIVEN_KEY;
    const { result, rerender } = renderHook(() => useExperimentVariant(experimentKey, GIVEN_FALLBACK));
    await waitFor(() => expect(result.current).toEqual({ variant: "grid_s3_b_d3", isLoading: false }));

    // WHEN the hook is asked for another experiment, whose request is still pending
    const givenOtherKey = "other_experiment";
    experimentKey = givenOtherKey;
    rerender();

    // THEN it gives the loading fallback, not the previous experiment's variant
    expect(result.current).toEqual({ variant: GIVEN_FALLBACK, isLoading: true });

    // AND WHEN the request resolves
    const givenOtherVariant = "VARIANT_B";
    resolveSecondRequest({ [givenOtherKey]: { variant: givenOtherVariant, in_experiment: true } });

    // THEN it gives the other experiment's variant
    await waitFor(() => expect(result.current).toEqual({ variant: givenOtherVariant, isLoading: false }));
  });

  test("should give the fallback when the experiment is not configured", async () => {
    // GIVEN the user has no assignment in the experiment (not configured, feature off, or the request failed)
    givenAssignments({});

    // WHEN the hook is used
    const { result } = renderHook(() => useExperimentVariant(GIVEN_KEY, GIVEN_FALLBACK));

    // THEN it gives the fallback
    await waitFor(() => expect(result.current).toEqual({ variant: GIVEN_FALLBACK, isLoading: false }));
  });
});
