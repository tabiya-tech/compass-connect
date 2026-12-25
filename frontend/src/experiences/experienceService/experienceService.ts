import { getBackendUrl } from "src/envService";
import { getRestAPIErrorFactory, RestAPIErrorFactory } from "src/error/restAPIError/RestAPIError";
import { customFetch } from "src/utils/customFetch/customFetch";
import { StatusCodes } from "http-status-codes";
import ErrorConstants from "src/error/restAPIError/RestAPIError.constants";
import {
  Experience,
  LinkSkillsResponse,
  LinkSkillsStatus,
  UpdateExperienceRequest,
} from "src/experiences/experienceService/experiences.types";

const VALID_LINK_SKILLS_STATUSES: ReadonlySet<string> = new Set<LinkSkillsStatus>([
  "completed",
  "in_progress",
  "failed",
]);

function isLinkSkillsResponse(value: unknown): value is LinkSkillsResponse {
  return (
    typeof value === "object" &&
    value !== null &&
    "status" in value &&
    typeof (value as { status: unknown }).status === "string" &&
    VALID_LINK_SKILLS_STATUSES.has((value as { status: string }).status)
  );
}

export default class ExperienceService {
  readonly experiencesEndpointUrl: string;
  readonly apiServeUrl: string;

  private static instance: ExperienceService;

  /**
   * Get the singleton instance of ExperienceService.
   * @returns {ExperienceService} The singleton instance.
   */
  public static getInstance(): ExperienceService {
    if (!ExperienceService.instance) {
      ExperienceService.instance = new ExperienceService();
    }
    return ExperienceService.instance;
  }

  private constructor() {
    this.apiServeUrl = getBackendUrl();
    this.experiencesEndpointUrl = `${this.apiServeUrl}/conversations`;
  }

  private async parseJsonResponse<T>(response: Response, errorFactory: RestAPIErrorFactory): Promise<T> {
    const responseBody = await response.text();
    try {
      return JSON.parse(responseBody) as T;
    } catch (error: unknown) {
      throw errorFactory(
        response.status,
        ErrorConstants.ErrorCodes.INVALID_RESPONSE_BODY,
        "Response did not contain valid JSON",
        {
          responseBody,
          error,
        }
      );
    }
  }

  async getExperiences(sessionId: number, deleted: boolean = false): Promise<Experience[]> {
    const constructedExperiencesUrl = `${this.experiencesEndpointUrl}/${sessionId}/experiences?deleted=${deleted}`;
    const errorFactory = getRestAPIErrorFactory(
      "ExperienceService",
      "getExperiences",
      "GET",
      constructedExperiencesUrl
    );

    const response = await customFetch(constructedExperiencesUrl, {
      method: "GET",
      headers: {
        "Content-Type": "application/json",
      },
      expectedStatusCode: StatusCodes.OK,
      serviceName: "ExperienceService",
      serviceFunction: "getExperiences",
      failureMessage: "Failed to retrieve experiences",
      expectedContentType: "application/json",
      retryOnFailedToFetch: true,
    });

    return this.parseJsonResponse<Experience[]>(response, errorFactory);
  }

  async updateExperience(
    sessionId: number,
    experienceId: string,
    updatedFields: UpdateExperienceRequest
  ): Promise<Experience> {
    const serviceName = "ExperienceService";
    const serviceFunction = "updateExperience";
    const method = "PATCH";
    const experienceURL = `${this.apiServeUrl}/conversations/${sessionId}/experiences/${experienceId}`;
    const errorFactory = getRestAPIErrorFactory(serviceName, serviceFunction, method, experienceURL);

    const response = await customFetch(experienceURL, {
      method: method,
      headers: {
        "Content-Type": "application/json",
      },
      body: JSON.stringify(updatedFields),
      expectedStatusCode: StatusCodes.OK,
      serviceName,
      serviceFunction,
      failureMessage: `Failed to update experience with UUID ${experienceId}`,
      expectedContentType: "application/json",
    });

    return this.parseJsonResponse<Experience>(response, errorFactory);
  }

  async getUneditedExperience(sessionId: number, experienceId: string): Promise<Experience> {
    const serviceName = "ExperienceService";
    const serviceFunction = "getUneditedExperience";
    const method = "GET";
    const experienceURL = `${this.apiServeUrl}/conversations/${sessionId}/experiences/${experienceId}/unedited`;
    const errorFactory = getRestAPIErrorFactory(serviceName, serviceFunction, method, experienceURL);

    const response = await customFetch(experienceURL, {
      method: method,
      headers: {
        "Content-Type": "application/json",
      },
      expectedStatusCode: StatusCodes.OK,
      serviceName,
      serviceFunction,
      failureMessage: `Failed to retrieve experience with UUID ${experienceId}`,
      expectedContentType: "application/json",
      retryOnFailedToFetch: true,
    });

    return this.parseJsonResponse<Experience>(response, errorFactory);
  }

  async deleteExperience(sessionId: number, experienceId: string): Promise<void> {
    const serviceName = "ExperienceService";
    const serviceFunction = "deleteExperience";
    const method = "DELETE";
    const experienceURL = `${this.apiServeUrl}/conversations/${sessionId}/experiences/${experienceId}`;

    await customFetch(experienceURL, {
      method: method,
      expectedStatusCode: StatusCodes.NO_CONTENT,
      serviceName: serviceName,
      serviceFunction: serviceFunction,
      failureMessage: `Failed to delete experience with UUID ${experienceId}`,
    });
  }

  /**
   * Link the skills of the experiences the last conversation turn left to the frontend
   * (`experiences_pending_skills`). The request lasts as long as the linking does and returns
   * the linking status (`completed`, `in_progress`, or `failed`) and counts; fetch the
   * experiences afterwards to see the skills.
   *
   * Experiences that failed several times are reported as `failed` without being linked again, unless
   * `retryExhausted` is set, which is only for a retry the user asked for.
   */
  async linkSkills(sessionId: number, { retryExhausted = false } = {}): Promise<LinkSkillsResponse> {
    const query = retryExhausted ? "?retry_exhausted=true" : "";
    const url = `${this.experiencesEndpointUrl}/${sessionId}/experiences/link-skills${query}`;
    const errorFactory = getRestAPIErrorFactory("ExperienceService", "linkSkills", "POST", url);
    const response = await customFetch(url, {
      method: "POST",
      expectedStatusCode: StatusCodes.OK,
      serviceName: "ExperienceService",
      serviceFunction: "linkSkills",
      failureMessage: "Failed to link the skills of the experiences",
      expectedContentType: "application/json",
    });

    const linkSkillsResponse = await this.parseJsonResponse<unknown>(response, errorFactory);
    if (!isLinkSkillsResponse(linkSkillsResponse)) {
      throw errorFactory(
        response.status,
        ErrorConstants.ErrorCodes.INVALID_RESPONSE_BODY,
        "Response did not contain a valid link skills status",
        {
          responseBody: linkSkillsResponse,
        }
      );
    }
    return linkSkillsResponse;
  }

  async restoreDeletedExperience(sessionId: number, experienceId: string): Promise<Experience> {
    const url = `${this.experiencesEndpointUrl}/${sessionId}/experiences/${experienceId}/restore`;
    const errorFactory = getRestAPIErrorFactory("ExperienceService", "restoreDeletedExperience", "POST", url);
    const response = await customFetch(url, {
      method: "POST",
      expectedStatusCode: StatusCodes.OK,
      serviceName: "ExperienceService",
      serviceFunction: "restoreExperience",
      failureMessage: `Failed to restore experience with UUID ${experienceId}`,
    });

    return this.parseJsonResponse<Experience>(response, errorFactory);
  }
}
