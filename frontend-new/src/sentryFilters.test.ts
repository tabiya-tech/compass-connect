import "src/_test_utilities/consoleMock";

import type { ErrorEvent, EventHint } from "@sentry/react";
import {
  CLIENT_ERROR_STATUS_CODES,
  findMatchingNoiseFilter,
  getErrorChain,
  SENTRY_NOISE_FILTERS,
  USER_AUTH_ERROR_CODES,
} from "./sentryFilters";
import { RestAPIError } from "src/error/restAPIError/RestAPIError";
import ErrorConstants from "src/error/restAPIError/RestAPIError.constants";
import { FirebaseError } from "src/error/FirebaseError/firebaseError";
import { FirebaseErrorCodes } from "src/error/FirebaseError/firebaseError.constants";

function givenRestAPIError(statusCode: number, errorCode: string = ErrorConstants.ErrorCodes.API_ERROR): RestAPIError {
  return new RestAPIError("Service", "fn", "GET", "/path", statusCode, errorCode, "Request failed");
}

function givenEvent(overrides: Partial<ErrorEvent> = {}): ErrorEvent {
  return { type: undefined, ...overrides } as ErrorEvent;
}

function categoryOf(event: ErrorEvent, hint?: EventHint): string | undefined {
  return findMatchingNoiseFilter(event, hint)?.category;
}

describe("sentryFilters", () => {
  test("every filter should have a unique category and a reason", () => {
    // GIVEN the registered noise filters
    const givenFilters = SENTRY_NOISE_FILTERS;

    // WHEN collecting their categories
    const actualCategories = givenFilters.map((filter) => filter.category);

    // THEN the categories are unique
    expect(new Set(actualCategories).size).toBe(actualCategories.length);
    // AND every filter explains why it suppresses events
    givenFilters.forEach((filter) => expect(filter.reason.length).toBeGreaterThan(0));
  });

  describe("network-connection-drop", () => {
    test("should match a RestAPIError with FAILED_TO_FETCH", () => {
      // GIVEN a fetch that failed because the network was unavailable
      const givenError = givenRestAPIError(0, ErrorConstants.ErrorCodes.FAILED_TO_FETCH);

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

      // THEN the event is suppressed as a network drop
      expect(actualCategory).toBe("network-connection-drop");
    });

    test("should match a wrapper error whose cause is a network drop", () => {
      // GIVEN a handled wrapper error caused by a network drop
      const givenCause = givenRestAPIError(0, ErrorConstants.ErrorCodes.FAILED_TO_FETCH);
      const givenError = new Error("Failed to send message", { cause: givenCause });

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

      // THEN the event is suppressed as a network drop
      expect(actualCategory).toBe("network-connection-drop");
    });

    test.each(["Failed to fetch", "Load failed", "NetworkError when attempting to fetch resource."])(
      "should match a browser network error '%s'",
      (givenMessage) => {
        // GIVEN a browser network error
        const givenError = new TypeError(givenMessage);

        // WHEN finding the matching filter
        const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

        // THEN the event is suppressed as a network drop
        expect(actualCategory).toBe("network-connection-drop");
      }
    );

    test("should match a Firebase network error", () => {
      // GIVEN a Firebase network error
      const givenError = new FirebaseError("Auth", "login", "auth/network-request-failed", "network error");

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

      // THEN the event is suppressed as a network drop
      expect(actualCategory).toBe("network-connection-drop");
    });

    test("should not match a status-0 API_ERROR (e.g. retries exhausted on 5xx)", () => {
      // GIVEN a status-0 API_ERROR that is not a network drop
      const givenError = givenRestAPIError(0, ErrorConstants.ErrorCodes.API_ERROR);

      // WHEN finding the matching filter
      const actualFilter = findMatchingNoiseFilter(givenEvent(), { originalException: givenError });

      // THEN the event is still sent
      expect(actualFilter).toBeUndefined();
    });
  });

  describe("client-error-response", () => {
    test.each(Array.from(CLIENT_ERROR_STATUS_CODES))("should match a RestAPIError with status %s", (givenStatus) => {
      // GIVEN a response with a status caused by the user
      const givenError = givenRestAPIError(givenStatus);

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

      // THEN the event is suppressed as a client error
      expect(actualCategory).toBe("client-error-response");
    });

    test.each([403, 422, 500, 503])("should not match a RestAPIError with status %s", (givenStatus) => {
      // GIVEN a response that points at a defect
      const givenError = givenRestAPIError(givenStatus);

      // WHEN finding the matching filter
      const actualFilter = findMatchingNoiseFilter(givenEvent(), { originalException: givenError });

      // THEN the event is still sent
      expect(actualFilter).toBeUndefined();
    });
  });

  describe("user-auth-outcome", () => {
    test.each(Array.from(USER_AUTH_ERROR_CODES))("should match a FirebaseError with code %s", (givenCode) => {
      // GIVEN an authentication outcome caused by the user
      const givenError = new FirebaseError("Auth", "login", givenCode, "auth failed");

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

      // THEN the event is suppressed as a user auth outcome
      expect(actualCategory).toBe("user-auth-outcome");
    });

    test("should match the native Firebase error code property", () => {
      // GIVEN a native Firebase SDK error, which carries `code` instead of `errorCode`
      const givenError = Object.assign(new Error("Firebase: Error"), { code: FirebaseErrorCodes.WRONG_PASSWORD });

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

      // THEN the event is suppressed as a user auth outcome
      expect(actualCategory).toBe("user-auth-outcome");
    });

    test("should match the plain invalid registration code error", () => {
      // GIVEN the error thrown by social sign-in for an invalid registration code
      const givenError = new Error("The registration code is invalid");

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenEvent(), { originalException: givenError });

      // THEN the event is suppressed as a user auth outcome
      expect(actualCategory).toBe("user-auth-outcome");
    });

    test("should not match an internal Firebase error", () => {
      // GIVEN an internal Firebase error
      const givenError = new FirebaseError("Auth", "login", FirebaseErrorCodes.INTERNAL_ERROR, "internal");

      // WHEN finding the matching filter
      const actualFilter = findMatchingNoiseFilter(givenEvent(), { originalException: givenError });

      // THEN the event is still sent
      expect(actualFilter).toBeUndefined();
    });
  });

  describe("browser-extension", () => {
    test("should match an exception with a frame from a browser extension", () => {
      // GIVEN an exception thrown from a browser extension
      const givenExtensionEvent = givenEvent({
        exception: {
          values: [
            {
              type: "TypeError",
              value: "x is undefined",
              stacktrace: { frames: [{ filename: "chrome-extension://abc/content.js" }] },
            },
          ],
        },
      });

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenExtensionEvent);

      // THEN the event is suppressed as a browser extension error
      expect(actualCategory).toBe("browser-extension");
    });

    test.each([
      [
        "a mixed extension and application stack",
        [{ filename: "chrome-extension://abc/content.js" }, { filename: "https://app/static/js/main.js" }],
      ],
      ["an extension frame and a frame without a filename", [{ filename: "chrome-extension://abc/content.js" }, {}]],
      ["an empty stack", []],
    ])("should not match %s", (_description, givenFrames) => {
      // GIVEN an exception whose stack does not consist only of browser extension frames
      const givenNonExtensionEvent = givenEvent({
        exception: { values: [{ type: "TypeError", value: "x is undefined", stacktrace: { frames: givenFrames } }] },
      });

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenNonExtensionEvent);

      // THEN the event is still reported
      expect(actualCategory).toBeUndefined();
    });
  });

  describe("benign-browser-noise", () => {
    test("should match a ResizeObserver loop error", () => {
      // GIVEN a ResizeObserver loop error
      const givenNoiseEvent = givenEvent({
        exception: { values: [{ type: "Error", value: "ResizeObserver loop limit exceeded" }] },
      });

      // WHEN finding the matching filter
      const actualCategory = categoryOf(givenNoiseEvent);

      // THEN the event is suppressed as benign browser noise
      expect(actualCategory).toBe("benign-browser-noise");
    });
  });

  test("should not match an unhandled bug in our code", () => {
    // GIVEN an unhandled ReferenceError thrown by our code
    const givenError = new ReferenceError("grey is not defined");
    const givenBugEvent = givenEvent({
      exception: {
        values: [
          {
            type: "ReferenceError",
            value: givenError.message,
            stacktrace: { frames: [{ filename: "https://app/static/js/main.js" }] },
          },
        ],
      },
    });

    // WHEN finding the matching filter
    const actualFilter = findMatchingNoiseFilter(givenBugEvent, { originalException: givenError });

    // THEN the event is still sent
    expect(actualFilter).toBeUndefined();
  });

  test("should never filter user feedback", () => {
    // GIVEN a feedback event that would otherwise match a noise filter
    const givenFeedbackEvent = givenEvent({ type: "feedback" } as unknown as Partial<ErrorEvent>);
    const givenError = givenRestAPIError(0, ErrorConstants.ErrorCodes.FAILED_TO_FETCH);

    // WHEN finding the matching filter
    const actualFilter = findMatchingNoiseFilter(givenFeedbackEvent, { originalException: givenError });

    // THEN the feedback is still sent
    expect(actualFilter).toBeUndefined();
  });

  describe("getErrorChain", () => {
    test("should return the error and its causes, and stop on a cycle", () => {
      // GIVEN an error chain with a cycle
      const givenRoot = new Error("root");
      const givenWrapper = new Error("wrapper", { cause: givenRoot });
      (givenRoot as { cause?: unknown }).cause = givenWrapper;

      // WHEN collecting the chain
      const actualChain = getErrorChain(givenWrapper);

      // THEN each error appears once, outermost first
      expect(actualChain).toEqual([givenWrapper, givenRoot]);
    });
  });
});
