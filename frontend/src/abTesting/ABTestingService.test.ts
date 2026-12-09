import "src/_test_utilities/consoleMock";
import "src/_test_utilities/envServiceMock";

import { StatusCodes } from "http-status-codes";
import { setupAPIServiceSpy } from "src/_test_utilities/fetchSpy";
import ABTestingService from "src/abTesting/ABTestingService";
import { ABTestAssignments } from "src/abTesting/types";
import AuthenticationStateService from "src/auth/services/AuthenticationState.service";
import { TabiyaUser } from "src/auth/auth.types";

function givenLoggedInUser(userId: string): void {
  jest
    .spyOn(AuthenticationStateService.getInstance(), "getUser")
    .mockReturnValue({ id: userId } as unknown as TabiyaUser);
}

const givenAssignments: ABTestAssignments = {
  compass_experience: { arm: "grid_s3_b_d3", in_ab_test: true },
};

function freshService(): ABTestingService {
  // the service caches per session, so each test starts from a new instance
  (ABTestingService as unknown as { instance: ABTestingService | undefined }).instance = undefined;
  return ABTestingService.getInstance();
}

describe("ABTestingService", () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  test("should get the assignments for the session", async () => {
    // GIVEN the backend assigned the user
    const fetchSpy = setupAPIServiceSpy(StatusCodes.OK, givenAssignments, "application/json;charset=UTF-8");
    const givenSessionId = 42;

    // WHEN the assignments for the session are requested
    const actual = await freshService().getAssignments(givenSessionId);

    // THEN the backend's assignments are returned
    expect(actual).toEqual(givenAssignments);
    // AND they were requested for that session
    expect(fetchSpy).toHaveBeenCalledWith(
      `mock-backend-url/ab-tests/assignments?session_id=${givenSessionId}`,
      expect.objectContaining({ method: "GET" })
    );
  });

  test("should request without a session when there is none", async () => {
    // GIVEN the backend assigned the user
    const fetchSpy = setupAPIServiceSpy(StatusCodes.OK, givenAssignments, "application/json;charset=UTF-8");

    // WHEN the assignments are requested without a session
    await freshService().getAssignments(null);

    // THEN no session is sent
    expect(fetchSpy).toHaveBeenCalledWith(
      "mock-backend-url/ab-tests/assignments",
      expect.objectContaining({ method: "GET" })
    );
  });

  test("should request once per session", async () => {
    // GIVEN the backend assigned the user
    const fetchSpy = setupAPIServiceSpy(StatusCodes.OK, givenAssignments, "application/json;charset=UTF-8");
    const service = freshService();

    // WHEN the same session's assignments are requested twice
    await service.getAssignments(1);
    await service.getAssignments(1);

    // THEN the backend is called once
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  test("should not share one user's assignments with the next user who logs in", async () => {
    // GIVEN the backend assigned the users
    const fetchSpy = setupAPIServiceSpy(StatusCodes.OK, givenAssignments, "application/json;charset=UTF-8");
    const service = freshService();

    // WHEN one user's assignments are requested, and then another's who logged in after them, for the same session
    givenLoggedInUser("user-a");
    await service.getAssignments(null);
    givenLoggedInUser("user-b");
    await service.getAssignments(null);

    // THEN the backend is asked for each user
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  test("should have no assignments, and ask again next time, when the request fails", async () => {
    // GIVEN the request fails
    const errorSpy = jest.spyOn(console, "error").mockImplementation(() => {});
    const givenError = new Error("network down");
    const fetchSpy = jest
      .spyOn(require("src/utils/customFetch/customFetch"), "customFetch")
      .mockRejectedValueOnce(givenError);
    const service = freshService();

    // WHEN the assignments are requested
    const actual = await service.getAssignments(1);

    // THEN there are none, and the error is logged
    expect(actual).toEqual({});
    expect(errorSpy).toHaveBeenCalledWith(expect.objectContaining({ cause: givenError }));

    // AND WHEN they are requested again, after the backend recovered
    fetchSpy.mockResolvedValueOnce(new Response(JSON.stringify(givenAssignments), { status: StatusCodes.OK }));
    const retried = await service.getAssignments(1);

    // THEN the backend is asked again
    expect(retried).toEqual(givenAssignments);
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });
});
