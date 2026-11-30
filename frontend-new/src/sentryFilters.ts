import type { ErrorEvent, EventHint } from "@sentry/react";
import { RestAPIError } from "src/error/restAPIError/RestAPIError";
import ErrorConstants from "src/error/restAPIError/RestAPIError.constants";
import { FirebaseErrorCodes } from "src/error/FirebaseError/firebaseError.constants";

/**
 * A category of Sentry events that are known noise: expected, handled or caused by the user or the
 * browser, and not a defect in our code.
 *
 * This list is the single place where events are suppressed. To restore a category, remove its entry.
 */
export interface SentryNoiseFilter {
  /** A stable name for the category, used in tests and documentation. */
  category: string;
  /** Why the category is noise, so that it can be found and judged later. */
  reason: string;
  /** Returns true if the event belongs to this category and must not be sent. */
  matches: (event: ErrorEvent, errors: unknown[]) => boolean;
}

/**
 * Response statuses that are an expected outcome of what the user did, not a defect.
 * 403 (forbidden) and 422 (unprocessable) are deliberately not here: they usually mean our client
 * sent something the backend does not accept, which is a bug.
 */
export const CLIENT_ERROR_STATUS_CODES: ReadonlySet<number> = new Set([
  400, // bad request, e.g. an invalid invitation code
  401, // the session expired and could not be refreshed
  404, // the resource does not exist (yet), e.g. a user without preferences
  409, // conflict, e.g. the resource was already created
  413, // payload too large, e.g. a CV file over the size limit
  429, // rate limited
]);

/**
 * Firebase authentication outcomes caused by what the user entered or did. Each one is shown to the
 * user as a friendly message.
 */
export const USER_AUTH_ERROR_CODES: ReadonlySet<string> = new Set([
  FirebaseErrorCodes.EMAIL_ALREADY_IN_USE,
  FirebaseErrorCodes.EMAIL_NOT_VERIFIED,
  FirebaseErrorCodes.EMAIL_ALREADY_VERIFIED,
  FirebaseErrorCodes.INVALID_CREDENTIAL,
  FirebaseErrorCodes.INVALID_EMAIL,
  FirebaseErrorCodes.WEAK_PASSWORD,
  FirebaseErrorCodes.USER_DISABLED,
  FirebaseErrorCodes.USER_NOT_FOUND,
  FirebaseErrorCodes.WRONG_PASSWORD,
  FirebaseErrorCodes.TOO_MANY_REQUESTS,
  FirebaseErrorCodes.POPUP_CLOSED_BY_USER,
  FirebaseErrorCodes.INVALID_LOGIN_METHOD,
  FirebaseErrorCodes.INVALID_REGISTRATION_CODE,
  FirebaseErrorCodes.INVALID_REGISTRATION_TYPE,
  FirebaseErrorCodes.INVALID_INVITATION_CODE,
  FirebaseErrorCodes.INVALID_INVITATION_TYPE,
  "auth/cancelled-popup-request",
  "auth/user-cancelled",
]);

/** Messages of plain errors thrown for an invalid registration code (social sign-in). */
const USER_AUTH_ERROR_MESSAGES: ReadonlySet<string> = new Set([
  "The registration code is invalid",
  "The invitation code is not for registration",
]);

const FIREBASE_NETWORK_ERROR_CODE = "auth/network-request-failed";

/** The messages browsers use when a fetch fails because the network is unavailable. */
const NETWORK_ERROR_MESSAGE_PATTERN =
  /^(TypeError: )?(failed to fetch|load failed|networkerror when attempting to fetch resource\.?|network request failed)$/i;

const BROWSER_EXTENSION_URL_PATTERN = /^(chrome|moz|safari|safari-web|ms-browser)-extension:\/\//i;

const BROWSER_NOISE_MESSAGE_PATTERNS: RegExp[] = [
  // Benign: the browser could not deliver all resize notifications in one frame.
  /ResizeObserver loop (limit exceeded|completed with undelivered notifications)/i,
  // Thrown by link scanners (e.g. Outlook Safe Links) that open our pages, not by real users.
  /Non-Error promise rejection captured with value: Object Not Found Matching Id/i,
];

function getErrorCode(error: unknown): string | undefined {
  if (!error || typeof error !== "object") return undefined;
  const { errorCode, code } = error as { errorCode?: unknown; code?: unknown };
  if (typeof errorCode === "string") return errorCode;
  if (typeof code === "string") return code;
  return undefined;
}

function getMessage(error: unknown): string | undefined {
  if (!error || typeof error !== "object") return undefined;
  const { message } = error as { message?: unknown };
  return typeof message === "string" ? message : undefined;
}

function getEventMessages(event: ErrorEvent): string[] {
  const messages: string[] = [];
  if (typeof event.message === "string") messages.push(event.message);
  for (const value of event.exception?.values ?? []) {
    if (value.value) messages.push(value.value);
    if (value.type && value.value) messages.push(`${value.type}: ${value.value}`);
  }
  return messages;
}

export const SENTRY_NOISE_FILTERS: SentryNoiseFilter[] = [
  {
    category: "network-connection-drop",
    reason:
      "The user's device lost its connection or the request was aborted before reaching the backend. " +
      "The app already shows a connection error, and nothing in our code failed. " +
      "Only FAILED_TO_FETCH is matched: other status-0 errors (e.g. retries exhausted on 5xx) are still reported.",
    matches: (_, errors) =>
      errors.some(
        (error) =>
          (error instanceof RestAPIError && error.errorCode === ErrorConstants.ErrorCodes.FAILED_TO_FETCH) ||
          getErrorCode(error) === FIREBASE_NETWORK_ERROR_CODE ||
          NETWORK_ERROR_MESSAGE_PATTERN.test(getMessage(error) ?? "")
      ),
  },
  {
    category: "client-error-response",
    reason:
      "The backend answered with a 4xx status that is an expected outcome of what the user did " +
      "(see CLIENT_ERROR_STATUS_CODES). The backend reports its own failures as 5xx.",
    matches: (_, errors) =>
      errors.some((error) => error instanceof RestAPIError && CLIENT_ERROR_STATUS_CODES.has(error.statusCode)),
  },
  {
    category: "user-auth-outcome",
    reason:
      "Sign-in or registration failed because of what the user entered or did (wrong password, invalid " +
      "registration code, closed the popup, ...). The user sees a friendly message; there is nothing to fix.",
    matches: (_, errors) =>
      errors.some((error) => {
        const code = getErrorCode(error);
        return (
          (code !== undefined && USER_AUTH_ERROR_CODES.has(code)) ||
          USER_AUTH_ERROR_MESSAGES.has(getMessage(error) ?? "")
        );
      }),
  },
  {
    category: "browser-extension",
    reason:
      "The error was thrown by code from a browser extension, not by our code. Only stacks made entirely of " +
      "extension frames are matched: a stack that also has an application frame, or a frame with a missing or " +
      "unknown filename, may be a defect in our code and is still reported.",
    matches: (event) =>
      (event.exception?.values ?? []).some((value) => {
        const frames = value.stacktrace?.frames ?? [];
        return frames.length > 0 && frames.every((frame) => BROWSER_EXTENSION_URL_PATTERN.test(frame.filename ?? ""));
      }),
  },
  {
    category: "benign-browser-noise",
    reason: "Known browser or bot noise that does not affect users (ResizeObserver notifications, link scanners).",
    matches: (event) =>
      getEventMessages(event).some((message) => BROWSER_NOISE_MESSAGE_PATTERNS.some((p) => p.test(message))),
  },
];

const MAX_CAUSE_DEPTH = 10;

/**
 * Returns the error and its chain of causes, so that a handled wrapper error (e.g. ChatError) is
 * recognised by its root cause (e.g. a network drop).
 */
export function getErrorChain(error: unknown): unknown[] {
  const chain: unknown[] = [];
  const seen = new Set<unknown>();
  let current = error;
  while (current && typeof current === "object" && !seen.has(current) && chain.length < MAX_CAUSE_DEPTH) {
    chain.push(current);
    seen.add(current);
    current = (current as { cause?: unknown }).cause;
  }
  return chain;
}

/**
 * Returns the noise filter that matches the event, or undefined if the event must be sent.
 * User feedback is never filtered.
 */
export function findMatchingNoiseFilter(
  event: ErrorEvent,
  hint: EventHint | undefined,
  filters: SentryNoiseFilter[] = SENTRY_NOISE_FILTERS
): SentryNoiseFilter | undefined {
  if ((event as { type?: string }).type === "feedback") {
    return undefined;
  }
  const errors = getErrorChain(hint?.originalException);
  return filters.find((filter) => filter.matches(event, errors));
}
