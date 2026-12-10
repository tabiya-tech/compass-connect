// mute chatty console
import "src/_test_utilities/consoleMock";

jest.mock("firebase/app", () => ({
  getApps: jest.fn().mockReturnValue([]),
  initializeApp: jest.fn().mockReturnValue({ name: "experiments" }),
}));
jest.mock("firebase/analytics", () => ({
  getAnalytics: jest.fn(),
  isSupported: jest.fn().mockResolvedValue(false),
  logEvent: jest.fn(),
}));
jest.mock("firebase/installations", () => ({
  getInstallations: jest.fn(),
  deleteInstallations: jest.fn().mockResolvedValue(undefined),
}));
jest.mock("firebase/remote-config", () => ({
  getRemoteConfig: jest.fn(),
  fetchAndActivate: jest.fn().mockResolvedValue(true),
  getValue: jest.fn(),
}));
jest.mock("src/envService", () => ({
  getFirebaseAPIKey: jest.fn().mockReturnValue("given-api-key"),
  getFirebaseDomain: jest.fn().mockReturnValue("given-domain"),
  getFirebaseProjectId: jest.fn().mockReturnValue("given-project"),
  getFirebaseAppId: jest.fn().mockReturnValue("given-app-id"),
  getFirebaseMeasurementId: jest.fn().mockReturnValue("given-measurement-id"),
}));

jest.mock("src/userPreferences/UserPreferencesStateService", () => {
  const instance = { getUserPreferences: jest.fn().mockReturnValue(null) };
  return { __esModule: true, default: { getInstance: () => instance } };
});

type CompassExperienceModule = typeof import("src/experiments/compassExperience");

describe("compassExperience", () => {
  let remoteConfig: { settings: Record<string, number>; defaultConfig: Record<string, string> };

  // the module keeps the current user in memory, so load a fresh copy per test
  const loadModule = (): CompassExperienceModule => {
    let module: CompassExperienceModule;
    jest.isolateModules(() => {
      module = require("src/experiments/compassExperience");
    });
    return module!;
  };

  const givenRemoteConfigValue = (value: string) => {
    const { getValue } = require("firebase/remote-config");
    getValue.mockReturnValue({ asString: () => value });
  };

  beforeEach(() => {
    jest.clearAllMocks();
    localStorage.clear();
    remoteConfig = { settings: {}, defaultConfig: {} };
    require("firebase/remote-config").getRemoteConfig.mockReturnValue(remoteConfig);
  });

  test("should fetch the arm on login without a fresh draw for the first user on the browser", async () => {
    // GIVEN Remote Config assigns the lite arm
    givenRemoteConfigValue("lite");
    const { onCompassExperienceUserChanged, getCompassExperience, CompassExperience } = loadModule();

    // WHEN the first user ever logs in on this browser
    onCompassExperienceUserChanged("user-1");

    // THEN the arm from Remote Config is returned
    expect(await getCompassExperience()).toBe(CompassExperience.LITE);
    // AND the Firebase installation is kept
    expect(require("firebase/installations").deleteInstallations).not.toHaveBeenCalled();
  });

  test("should keep the arm when the same user logs in again", async () => {
    // GIVEN a user already got their arm on this browser
    givenRemoteConfigValue("lite");
    loadModule().onCompassExperienceUserChanged("user-1");

    // WHEN the same user comes back (e.g. a page reload)
    const { onCompassExperienceUserChanged, getCompassExperience } = loadModule();
    onCompassExperienceUserChanged("user-1");
    await getCompassExperience();

    // THEN no fresh draw happens
    expect(require("firebase/installations").deleteInstallations).not.toHaveBeenCalled();
    // AND the fetch cache is used
    expect(remoteConfig.settings.minimumFetchIntervalMillis).toBeGreaterThan(0);
  });

  test("should draw again when a different user logs in on the same browser", async () => {
    // GIVEN a user got their arm on this browser and logged out
    givenRemoteConfigValue("classic");
    const { onCompassExperienceUserChanged, getCompassExperience } = loadModule();
    onCompassExperienceUserChanged("user-1");
    await getCompassExperience();
    onCompassExperienceUserChanged(null);

    // WHEN a different user logs in
    onCompassExperienceUserChanged("user-2");
    await getCompassExperience();

    // THEN the Firebase installation is deleted, so Firebase assigns again
    expect(require("firebase/installations").deleteInstallations).toHaveBeenCalledTimes(1);
    // AND the fetch skips the cache
    expect(remoteConfig.settings.minimumFetchIntervalMillis).toBe(0);
  });

  test("should do nothing when the same user is set again in the same session", async () => {
    // GIVEN a logged-in user
    givenRemoteConfigValue("lite");
    const { onCompassExperienceUserChanged, getCompassExperience } = loadModule();
    onCompassExperienceUserChanged("user-1");
    await getCompassExperience();

    // WHEN the same user is set again (e.g. a token refresh)
    onCompassExperienceUserChanged("user-1");
    await getCompassExperience();

    // THEN Remote Config is fetched only once
    expect(require("firebase/remote-config").fetchAndActivate).toHaveBeenCalledTimes(1);
  });

  describe("logCompassExperienceEvent", () => {
    const givenSavedExperience = (saved: string | undefined) => {
      const preferences = saved === undefined ? null : { experiments: { compass_experience: saved } };
      require("src/userPreferences/UserPreferencesStateService")
        .default.getInstance()
        .getUserPreferences.mockReturnValue(preferences);
    };

    beforeEach(() => {
      require("firebase/analytics").isSupported.mockResolvedValue(true);
      require("firebase/analytics").getAnalytics.mockReturnValue({ given: "analytics" });
    });

    test.each([
      ["no arm is saved for the user yet", undefined],
      ["the saved arm is this browser's arm", "lite"],
    ])("should log the event when %s", async (_description, givenSaved) => {
      // GIVEN Firebase assigned this browser the lite arm
      givenRemoteConfigValue("lite");
      // AND the user's saved arm
      givenSavedExperience(givenSaved);
      const { onCompassExperienceUserChanged, logCompassExperienceEvent, CompassExperienceEvent } = loadModule();
      onCompassExperienceUserChanged("user-1");

      // WHEN an experiment event is logged
      await logCompassExperienceEvent(CompassExperienceEvent.CONVERSATION_STARTED);

      // THEN it is sent to GA4, tagged with the arm
      expect(require("firebase/analytics").logEvent).toHaveBeenCalledWith(
        { given: "analytics" },
        CompassExperienceEvent.CONVERSATION_STARTED,
        { compass_experience: "lite" }
      );
    });

    test("should not log the event when this browser's arm is not the user's saved arm", async () => {
      // GIVEN Firebase assigned this browser the lite arm
      givenRemoteConfigValue("lite");
      // AND the user was saved in the classic arm (e.g. on another browser)
      givenSavedExperience("classic");
      const { onCompassExperienceUserChanged, logCompassExperienceEvent, CompassExperienceEvent } = loadModule();
      onCompassExperienceUserChanged("user-1");

      // WHEN an experiment event is logged
      await logCompassExperienceEvent(CompassExperienceEvent.CONVERSATION_STARTED);

      // THEN nothing is sent, so Firebase never counts this browser in the experiment
      expect(require("firebase/analytics").logEvent).not.toHaveBeenCalled();
    });
  });

  test("should fall back to classic when Remote Config fails", async () => {
    // GIVEN Remote Config fails
    require("firebase/remote-config").fetchAndActivate.mockRejectedValueOnce(new Error("offline"));
    const { onCompassExperienceUserChanged, getCompassExperience, CompassExperience } = loadModule();

    // WHEN a user logs in
    onCompassExperienceUserChanged("user-1");

    // THEN the user gets classic
    expect(await getCompassExperience()).toBe(CompassExperience.CLASSIC);
    // AND a warning is logged
    expect(console.warn).toHaveBeenCalled();
  });
});
