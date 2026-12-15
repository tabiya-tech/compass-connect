import { StatusCodes } from "http-status-codes";
import { getBackendUrl } from "src/envService";
import { customFetch } from "src/utils/customFetch/customFetch";
import { ABTestAssignments } from "src/abTesting/types";
import AuthenticationStateService from "src/auth/services/AuthenticationState.service";

/**
 * Gets the user's A/B test arms from the backend, which assigns them. The frontend never assigns arms itself, so it
 * always renders the same arm the backend uses.
 */
export default class ABTestingService {
  private static instance: ABTestingService;
  /**
   * The backend's response per user and session (or none), cached so every component asking about the same user and
   * session shares one request. Keyed by user too, so a user who logs in after another never gets their arms.
   * Nothing is assigned here: the backend assigns, this only remembers what it said.
   */
  private readonly backendResponseCache = new Map<string, Promise<ABTestAssignments>>();

  private constructor(private readonly assignmentsUrl: string) {}

  static getInstance(): ABTestingService {
    if (!ABTestingService.instance) {
      ABTestingService.instance = new ABTestingService(`${getBackendUrl()}/ab-tests/assignments`);
    }
    return ABTestingService.instance;
  }

  /**
   * Never rejects: when the request fails, there are no assignments, so every A/B test renders its fallback.
   *
   * @param sessionId - The user's current session. Without it, session-based A/B tests give their default arm.
   * @returns the user's assignment in every configured A/B test, by A/B test key.
   */
  getAssignments(sessionId: number | null): Promise<ABTestAssignments> {
    const userId = AuthenticationStateService.getInstance().getUser()?.id ?? null;
    const cacheKey = JSON.stringify([userId, sessionId]);
    let assignments = this.backendResponseCache.get(cacheKey);
    if (!assignments) {
      assignments = this.fetchAssignments(sessionId, cacheKey);
      this.backendResponseCache.set(cacheKey, assignments);
    }
    return assignments;
  }

  private async fetchAssignments(sessionId: number | null, cacheKey: string): Promise<ABTestAssignments> {
    const url = sessionId === null ? this.assignmentsUrl : `${this.assignmentsUrl}?session_id=${sessionId}`;
    try {
      const response = await customFetch(url, {
        method: "GET",
        expectedStatusCode: StatusCodes.OK,
        serviceName: "ABTestingService",
        serviceFunction: "getAssignments",
        failureMessage: `Failed to get the A/B test assignments for session ${sessionId}`,
        retryOnFailedToFetch: true,
      });
      return (await response.json()) as ABTestAssignments;
    } catch (e) {
      console.error(new Error("Failed to get the A/B test assignments, using the fallback arms", { cause: e }));
      // ask again next time
      this.backendResponseCache.delete(cacheKey);
      return {};
    }
  }
}
