//
// Firebase assigns arms per browser (Firebase Installation), not per account. So that every user gets their own draw,
// the variant is fetched on login, and when a different user logs in on the same browser the installation is deleted,
// which makes Firebase draw again for the new one. The same user reloading the page keeps their arm.
//
// The backend keeps the first arm it sees for a user, so the user's conversation never switches arm. On another
// browser Firebase may assign the other arm; there the experiment events are not logged, so Firebase never counts
// that browser and the results only contain browsers whose Firebase arm is the user's real arm.
//
// It uses its own named Firebase app, so the auth app and its config are left untouched, and nothing runs on import.
import { FirebaseApp, getApps, initializeApp } from "firebase/app";
import { Analytics, getAnalytics, isSupported as isAnalyticsSupported, logEvent } from "firebase/analytics";
import { deleteInstallations, getInstallations } from "firebase/installations";
import { fetchAndActivate, getRemoteConfig, getValue } from "firebase/remote-config";

import {
  getFirebaseAPIKey,
  getFirebaseAppId,
  getFirebaseDomain,
  getFirebaseMeasurementId,
  getFirebaseProjectId,
} from "src/envService";
import UserPreferencesStateService from "src/userPreferences/UserPreferencesStateService";

export enum CompassExperience {
  CLASSIC = "classic",
  LITE = "lite",
}

export const COMPASS_EXPERIENCE_PARAMETER = "compass_experience";

export enum CompassExperienceEvent {
  CONVERSATION_STARTED = "compass_conversation_started",
  CONVERSATION_COMPLETED = "compass_conversation_completed",
}

const EXPERIMENTS_FIREBASE_APP_NAME = "experiments";
// How often Remote Config may hit the network for the same user. A new user always fetches.
const MINIMUM_FETCH_INTERVAL_MILLIS = 60 * 60 * 1000;
const FETCH_TIMEOUT_MILLIS = 5000;
// The last user the arm was drawn for on this browser, to tell a reload from a different user logging in.
const LAST_ASSIGNED_USER_STORAGE_KEY = "compass_experience_last_user_id";

let analytics: Analytics | null = null;
let experiencePromise: Promise<CompassExperience> | null = null;
let currentUserId: string | null = null;

/**
 * The Firebase app used for Remote Config and Analytics, or null when the ids it needs are not configured.
 */
const getExperimentsFirebaseApp = (): FirebaseApp | null => {
  const existing = getApps().find((app) => app.name === EXPERIMENTS_FIREBASE_APP_NAME);
  if (existing) return existing;

  let projectId, appId, measurementId;
  try {
    projectId = getFirebaseProjectId();
    appId = getFirebaseAppId();
    measurementId = getFirebaseMeasurementId();
  } catch {
    return null; // not configured is the normal case (local, tests, env without the experiment)
  }
  if (!projectId || !appId || !measurementId) return null;

  return initializeApp(
    { apiKey: getFirebaseAPIKey(), authDomain: getFirebaseDomain(), projectId, appId, measurementId },
    EXPERIMENTS_FIREBASE_APP_NAME
  );
};

const toCompassExperience = (value: string): CompassExperience =>
  Object.values(CompassExperience).includes(value as CompassExperience)
    ? (value as CompassExperience)
    : CompassExperience.CLASSIC;

const getLastAssignedUserId = (): string | null => {
  try {
    return localStorage.getItem(LAST_ASSIGNED_USER_STORAGE_KEY);
  } catch {
    return null;
  }
};

const setLastAssignedUserId = (userId: string) => {
  try {
    localStorage.setItem(LAST_ASSIGNED_USER_STORAGE_KEY, userId);
  } catch {
    // not fatal: at worst the next login on this browser draws again
  }
};

/**
 * Fetch the variant for a user.
 * @param freshDraw - delete the Firebase installation first and skip the fetch cache, so Firebase assigns again.
 */
const loadCompassExperience = async (freshDraw: boolean): Promise<CompassExperience> => {
  try {
    const app = getExperimentsFirebaseApp();
    if (!app) return CompassExperience.CLASSIC;
    // A/B Testing on the web needs Analytics running on the client.
    if (!analytics && (await isAnalyticsSupported())) {
      analytics = getAnalytics(app);
    }
    if (freshDraw) {
      await deleteInstallations(getInstallations(app));
    }
    const remoteConfig = getRemoteConfig(app);
    remoteConfig.settings.minimumFetchIntervalMillis = freshDraw ? 0 : MINIMUM_FETCH_INTERVAL_MILLIS;
    remoteConfig.settings.fetchTimeoutMillis = FETCH_TIMEOUT_MILLIS;
    remoteConfig.defaultConfig = { [COMPASS_EXPERIENCE_PARAMETER]: CompassExperience.CLASSIC };

    await fetchAndActivate(remoteConfig);
    return toCompassExperience(getValue(remoteConfig, COMPASS_EXPERIENCE_PARAMETER).asString());
  } catch (e) {
    console.warn("Failed to load the compass experience from Remote Config, falling back to classic", e);
    return CompassExperience.CLASSIC;
  }
};

/**
 * Call whenever the logged-in user changes (login, registration, page reload with a session, logout).
 * A different user than the last one on this browser gets a fresh draw; the same user keeps their arm.
 */
export const onCompassExperienceUserChanged = (userId: string | null): void => {
  if (userId === currentUserId) return; // e.g. a token refresh for the same user
  currentUserId = userId;
  if (userId === null) {
    experiencePromise = null; // logged out: nothing to fetch until the next login
    return;
  }
  const lastAssignedUserId = getLastAssignedUserId();
  const freshDraw = lastAssignedUserId !== null && lastAssignedUserId !== userId;
  setLastAssignedUserId(userId);
  experiencePromise = loadCompassExperience(freshDraw);
};

/**
 * The variant the current user is assigned to. Never throws; falls back to classic.
 */
export const getCompassExperience = (): Promise<CompassExperience> => {
  experiencePromise ??= loadCompassExperience(false);
  return experiencePromise;
};

/**
 * The arm the backend saved for the user, from the preferences loaded at login. Null before their first message.
 */
const getSavedCompassExperience = (): CompassExperience | null => {
  const saved =
    UserPreferencesStateService.getInstance().getUserPreferences()?.experiments?.[COMPASS_EXPERIENCE_PARAMETER];
  return typeof saved === "string" && Object.values(CompassExperience).includes(saved as CompassExperience)
    ? (saved as CompassExperience)
    : null;
};

/**
 * Log an outcome event to GA4, tagged with the variant. No-op when Analytics is not available, and when Firebase
 * assigned this browser a different arm than the one saved for the user (see the note at the top of the file).
 */
export const logCompassExperienceEvent = async (
  event: CompassExperienceEvent,
  params: Record<string, string | number> = {}
): Promise<void> => {
  const experience = await getCompassExperience();
  if (!analytics) return;
  const savedExperience = getSavedCompassExperience();
  if (savedExperience && savedExperience !== experience) {
    console.debug(
      `Not logging ${event}: this browser's arm (${experience}) is not the user's arm (${savedExperience})`
    );
    return;
  }
  try {
    logEvent(analytics, event, { [COMPASS_EXPERIENCE_PARAMETER]: experience, ...params });
  } catch (e) {
    console.warn(`Failed to log ${event}`, e);
  }
};
