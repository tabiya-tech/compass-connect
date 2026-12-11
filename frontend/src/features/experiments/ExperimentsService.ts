import { StatusCodes } from "http-status-codes";
import { getBackendUrl } from "src/envService";
import { customFetch } from "src/utils/customFetch/customFetch";
import { ExperimentAssignments } from "src/features/experiments/types";
import AuthenticationStateService from "src/auth/services/AuthenticationState.service";

/**
 * Gets the user's experiment variants from the backend, which assigns them. The frontend never assigns variants
 * itself, so it always renders the same variant the backend uses.
 */
export default class ExperimentsService {
  private static instance: ExperimentsService;
  /**
   * The backend's response per user and session (or none), cached so every component asking about the same user and
   * session shares one request. Keyed by user too, so a user who logs in after another never gets their variants.
   * Nothing is assigned here: the backend assigns, this only remembers what it said.
   */
  private readonly backendResponseCache = new Map<string, Promise<ExperimentAssignments>>();

  private constructor(private readonly assignmentsUrl: string) {}

  static getInstance(): ExperimentsService {
    if (!ExperimentsService.instance) {
      ExperimentsService.instance = new ExperimentsService(`${getBackendUrl()}/features/experiments/assignments`);
    }
    return ExperimentsService.instance;
  }

  /**
   * Never rejects: when the request fails, there are no assignments, so every experiment renders its fallback.
   *
   * @param sessionId - The user's current session. Without it, session-based experiments give their default variant.
   * @returns the user's assignment in every configured experiment, by experiment key.
   */
  getAssignments(sessionId: number | null): Promise<ExperimentAssignments> {
    const userId = AuthenticationStateService.getInstance().getUser()?.id ?? null;
    const cacheKey = JSON.stringify([userId, sessionId]);
    let assignments = this.backendResponseCache.get(cacheKey);
    if (!assignments) {
      assignments = this.fetchAssignments(sessionId, cacheKey);
      this.backendResponseCache.set(cacheKey, assignments);
    }
    return assignments;
  }

  private async fetchAssignments(sessionId: number | null, cacheKey: string): Promise<ExperimentAssignments> {
    const url = sessionId === null ? this.assignmentsUrl : `${this.assignmentsUrl}?session_id=${sessionId}`;
    try {
      const response = await customFetch(url, {
        method: "GET",
        // 404: the experiments feature is off, so there are no experiments
        expectedStatusCode: [StatusCodes.OK, StatusCodes.NOT_FOUND],
        serviceName: "ExperimentsService",
        serviceFunction: "getAssignments",
        failureMessage: `Failed to get the experiment assignments for session ${sessionId}`,
        retryOnFailedToFetch: true,
      });
      if (response.status === StatusCodes.NOT_FOUND) {
        return {};
      }
      return (await response.json()) as ExperimentAssignments;
    } catch (e) {
      console.error(new Error("Failed to get the experiment assignments, using the fallback variants", { cause: e }));
      // ask again next time
      this.backendResponseCache.delete(cacheKey);
      return {};
    }
  }
}
