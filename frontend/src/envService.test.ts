// silence chatty console
import "src/_test_utilities/consoleMock";
import { EnvError } from "./error/commonErrors";
import {
  getBackendUrl,
  getEnv,
  getFirebaseAPIKey,
  getFirebaseDomain,
  getSentryDSN,
  getSentryEnabled,
  getSentryConfig,
  getSensitivePersonalDataRSAEncryptionKey,
  getSensitivePersonalDataRSAEncryptionKeyId,
  getSensitiveDataFields,
  ensureRequiredEnvVars,
  requiredEnvVariables,
  getTargetEnvironmentName,
  getApplicationLoginCode,
  getApplicationRegistrationCode,
  getMetricsEnabled,
  getMetricsConfig,
  getFeatures,
  getCvUploadEnabled,
  getLoginCodeDisabled,
  getRegistrationDisabled,
  getSocialAuthDisabled,
  getDefaultLocale,
  getSupportedLocales,
  getRegistrationCodeDisabled,
  getSkillsReportOutputConfigEnvVar,
  getFaqTutorialVideoUrl,
  getPartnerLogos,
  getDisabledModules,
  getLocaleTextOverrides,
  getCountryName,
  getProductName,
  getContactHref,
  getProgramSkillsVisibility,
  getSpeechConfig,
  DEFAULT_MAX_RECORDING_SECONDS,
  DEFAULT_MAX_TEXT_BYTES,
  MIN_MAX_TEXT_BYTES,
} from "./envService";
import { getRandomString } from "./_test_utilities/specialCharacters";
import { NEUTRAL_PRODUCT_NAME } from "./branding/neutralBranding";

test("getEnv should return the decoded environment variable value", () => {
  // GIVEN a key for an environment variable
  const key = "foo";
  // AND the environment variable is set to a base64 encoded string
  Object.defineProperty(window, "tabiyaConfig", {
    value: {
      foo: btoa("bar"),
    },
    writable: true,
  });
  // WHEN getEnv is called with the key
  const result = getEnv(key);
  // THEN expect the decoded URL to be returned
  expect(result).toBe("bar");
});

describe.each([
  ["FIREBASE_API_KEY", getFirebaseAPIKey],
  ["FIREBASE_AUTH_DOMAIN", getFirebaseDomain],
  ["BACKEND_URL", getBackendUrl],
  ["FRONTEND_SENTRY_DSN", getSentryDSN],
  ["FRONTEND_ENABLE_SENTRY", getSentryEnabled],
  ["FRONTEND_SENTRY_CONFIG", getSentryConfig],
  ["SENSITIVE_PERSONAL_DATA_RSA_ENCRYPTION_KEY", getSensitivePersonalDataRSAEncryptionKey],
  ["SENSITIVE_PERSONAL_DATA_RSA_ENCRYPTION_KEY_ID", getSensitivePersonalDataRSAEncryptionKeyId],
  ["FRONTEND_SENSITIVE_DATA_FIELDS", getSensitiveDataFields],
  ["TARGET_ENVIRONMENT_NAME", getTargetEnvironmentName],
  ["FRONTEND_LOGIN_CODE", getApplicationLoginCode],
  ["FRONTEND_REGISTRATION_CODE", getApplicationRegistrationCode],

  ["GLOBAL_DISABLE_LOGIN_CODE", getLoginCodeDisabled],
  ["FRONTEND_DISABLE_REGISTRATION", getRegistrationDisabled],
  ["FRONTEND_DISABLE_SOCIAL_AUTH", getSocialAuthDisabled],

  ["FRONTEND_ENABLE_METRICS", getMetricsEnabled],
  ["FRONTEND_METRICS_CONFIG", getMetricsConfig],
  ["GLOBAL_ENABLE_CV_UPLOAD", getCvUploadEnabled],
  ["FRONTEND_FEATURES", getFeatures],
  ["FRONTEND_SUPPORTED_LOCALES", getSupportedLocales],
  ["FRONTEND_DEFAULT_LOCALE", getDefaultLocale],
  ["GLOBAL_DISABLE_REGISTRATION_CODE", getRegistrationCodeDisabled],
  ["FRONTEND_SKILLS_REPORT_OUTPUT_CONFIG", getSkillsReportOutputConfigEnvVar],
  ["FRONTEND_FAQ_TUTORIAL_VIDEO_URL", getFaqTutorialVideoUrl],
])("Env Getters", (ENV_KEY, getterFn) => {
  describe(`${ENV_KEY} Getter (${getterFn.name}) tests`, () => {
    test(`getAPI should not fail if the ${ENV_KEY} is not set`, () => {
      // GIVEN the ENV_KEY environment variable is not set
      Object.defineProperty(window, "tabiyaConfig", {
        value: {},
        writable: true,
      });
      // WHEN getter Function is called
      const apiUrl = getterFn();
      // THEN expect it to return the appropriate default value
      expect(apiUrl).toBe("");
    });

    test.each([
      ["undefined", undefined],
      ["null", null],
    ])("getEnv should handle a key with a %s value gracefully", (_description: string, value) => {
      // GIVEN a key for an environment variable
      const key = "foo";
      // AND the environment variable is set to an invalid base64 encoded string
      Object.defineProperty(window, "tabiyaConfig", {
        value: {
          foo: value,
        },
        writable: true,
      });
      // WHEN getEnv is called with the key
      const result = getEnv(key);
      // THEN expect an empty string to be returned
      expect(result).toBe("");
    });

    test(`${getterFn.name} should return the correct value`, () => {
      // GIVEN the ENV_KEY environment variable is set to a base64 encoded unicode string
      const givenValue = `${ENV_KEY}_${getRandomString(10)}`;
      const utf8Bytes = new TextEncoder().encode(givenValue);
      const binary = String.fromCharCode(...utf8Bytes);

      Object.defineProperty(window, "tabiyaConfig", {
        value: {
          [ENV_KEY]: btoa(binary),
        },
        writable: true,
      });
      // WHEN getter Function is called
      const expectedValue = getterFn();
      // THEN expect it to return the decoded ENV_KEY
      expect(expectedValue).toBe(givenValue);
    });

    test("should handle base64 decoding errors gracefully", () => {
      // GIVEN the ENV KEY environment variable is set
      Object.defineProperty(window, "tabiyaConfig", {
        value: {
          [ENV_KEY]: "foo",
        },
        writable: true,
      });
      // AND the atob function will throw an error
      jest.spyOn(window, "atob").mockImplementationOnce(() => {
        throw new Error("atob error");
      });
      // WHEN getter Function is called
      const apiUrl = getterFn();
      // THEN expect it to return the appropriate default value
      expect(apiUrl).toBe("");
      // AND expect an error to have been logged
      expect(console.error).toHaveBeenCalledWith(
        new EnvError(`Error loading environment variable ${ENV_KEY}`, expect.any(Error))
      );
    });
  });
});

describe("FRONTEND_PARTNER_LOGOS Getter (getPartnerLogos) tests", () => {
  test("should return an empty array when the FRONTEND_PARTNER_LOGOS is not set", () => {
    // GIVEN the FRONTEND_PARTNER_LOGOS environment variable is not set
    Object.defineProperty(window, "tabiyaConfig", {
      value: {},
      writable: true,
    });
    // WHEN getPartnerLogos is called
    const actualPartnerLogos = getPartnerLogos();
    // THEN expect it to return an empty array
    expect(actualPartnerLogos).toEqual([]);
  });

  test("should return the decoded partner logos when the FRONTEND_PARTNER_LOGOS is set", () => {
    // GIVEN the FRONTEND_PARTNER_LOGOS environment variable is set to a base64 encoded JSON array
    const givenPartnerLogos = [
      { src: "/world-bank-logo.svg", alt: "World Bank", height: 28 },
      { src: "https://example.org/ministry.png", alt: "Ministry", height: 36, width: 120 },
    ];
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FRONTEND_PARTNER_LOGOS: btoa(JSON.stringify(givenPartnerLogos)),
      },
      writable: true,
    });
    // WHEN getPartnerLogos is called
    const actualPartnerLogos = getPartnerLogos();
    // THEN expect it to return the decoded partner logos
    expect(actualPartnerLogos).toEqual(givenPartnerLogos);
  });

  test("should drop entries that do not have a string src", () => {
    // GIVEN the FRONTEND_PARTNER_LOGOS contains an entry without a src
    const givenPartnerLogos = [{ src: "/valid.svg", alt: "Valid" }, { alt: "missing src" }];
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FRONTEND_PARTNER_LOGOS: btoa(JSON.stringify(givenPartnerLogos)),
      },
      writable: true,
    });
    // WHEN getPartnerLogos is called
    const actualPartnerLogos = getPartnerLogos();
    // THEN expect only the valid entry to be returned
    expect(actualPartnerLogos).toEqual([{ src: "/valid.svg", alt: "Valid" }]);
  });

  test("should return an empty array and log an error when the FRONTEND_PARTNER_LOGOS is not valid JSON", () => {
    // GIVEN the FRONTEND_PARTNER_LOGOS environment variable is set to an invalid JSON string
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FRONTEND_PARTNER_LOGOS: btoa("not-json"),
      },
      writable: true,
    });
    // WHEN getPartnerLogos is called
    const actualPartnerLogos = getPartnerLogos();
    // THEN expect it to return an empty array
    expect(actualPartnerLogos).toEqual([]);
    // AND expect an error to have been logged
    expect(console.error).toHaveBeenCalledWith(
      new EnvError("Error parsing FRONTEND_PARTNER_LOGOS JSON", expect.any(Error))
    );
  });

  test("should return an empty array and log an error when the FRONTEND_PARTNER_LOGOS is not a JSON array", () => {
    // GIVEN the FRONTEND_PARTNER_LOGOS environment variable is set to a JSON object (not an array)
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FRONTEND_PARTNER_LOGOS: btoa(JSON.stringify({ src: "/logo.svg" })),
      },
      writable: true,
    });
    // WHEN getPartnerLogos is called
    const actualPartnerLogos = getPartnerLogos();
    // THEN expect it to return an empty array
    expect(actualPartnerLogos).toEqual([]);
    // AND expect an error to have been logged
    expect(console.error).toHaveBeenCalledWith(new EnvError("FRONTEND_PARTNER_LOGOS must be a JSON array"));
  });
});

describe("FRONTEND_DISABLED_MODULES Getter (getDisabledModules) tests", () => {
  test("should return an empty array when the FRONTEND_DISABLED_MODULES is not set", () => {
    // GIVEN the FRONTEND_DISABLED_MODULES environment variable is not set
    Object.defineProperty(window, "tabiyaConfig", {
      value: {},
      writable: true,
    });
    // WHEN getDisabledModules is called
    const actualDisabledModules = getDisabledModules();
    // THEN expect it to return an empty array
    expect(actualDisabledModules).toEqual([]);
  });

  test("should return the decoded module ids, dropping entries that are not strings", () => {
    // GIVEN the FRONTEND_DISABLED_MODULES environment variable is set to a JSON array with a non-string entry
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FRONTEND_DISABLED_MODULES: btoa(JSON.stringify(["career_explorer", 42, "job_matching"])),
      },
      writable: true,
    });
    // WHEN getDisabledModules is called
    const actualDisabledModules = getDisabledModules();
    // THEN expect only the string ids to be returned
    expect(actualDisabledModules).toEqual(["career_explorer", "job_matching"]);
  });

  test("should return an empty array and log an error when the FRONTEND_DISABLED_MODULES is not valid JSON", () => {
    // GIVEN the FRONTEND_DISABLED_MODULES environment variable is set to an invalid JSON string
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FRONTEND_DISABLED_MODULES: btoa("not-json"),
      },
      writable: true,
    });
    // WHEN getDisabledModules is called
    const actualDisabledModules = getDisabledModules();
    // THEN expect it to return an empty array
    expect(actualDisabledModules).toEqual([]);
    // AND expect an error to have been logged
    expect(console.error).toHaveBeenCalledWith(
      new EnvError("Error parsing FRONTEND_DISABLED_MODULES JSON", expect.any(Error))
    );
  });

  test("should return an empty array and log an error when the FRONTEND_DISABLED_MODULES is not a JSON array", () => {
    // GIVEN the FRONTEND_DISABLED_MODULES environment variable is set to a JSON object (not an array)
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FRONTEND_DISABLED_MODULES: btoa(JSON.stringify({ career_explorer: true })),
      },
      writable: true,
    });
    // WHEN getDisabledModules is called
    const actualDisabledModules = getDisabledModules();
    // THEN expect it to return an empty array
    expect(actualDisabledModules).toEqual([]);
    // AND expect an error to have been logged
    expect(console.error).toHaveBeenCalledWith(new EnvError("FRONTEND_DISABLED_MODULES must be a JSON array"));
  });
});

describe("FRONTEND_LOCALE_TEXT_OVERRIDES Getter (getLocaleTextOverrides) tests", () => {
  const givenConfig = (value: string | undefined) =>
    Object.defineProperty(window, "tabiyaConfig", {
      value: value === undefined ? {} : { FRONTEND_LOCALE_TEXT_OVERRIDES: value },
      writable: true,
    });
  // base64 of the UTF-8 bytes, as the env.js generators write it
  const encode = (text: string) => btoa(String.fromCharCode(...Array.from(new TextEncoder().encode(text))));

  test("should return an empty object when the FRONTEND_LOCALE_TEXT_OVERRIDES is not set", () => {
    // GIVEN the FRONTEND_LOCALE_TEXT_OVERRIDES environment variable is not set
    givenConfig(undefined);
    // WHEN getLocaleTextOverrides is called
    // THEN expect it to return an empty object
    expect(getLocaleTextOverrides()).toEqual({});
  });

  test("should return the decoded overrides, keeping accented characters", () => {
    // GIVEN overrides with accented characters
    const givenOverrides = { "es-ES": { "home.hero.headline1": "Descubramos tus habilidades y fortalezas también" } };
    givenConfig(encode(JSON.stringify(givenOverrides)));
    // WHEN getLocaleTextOverrides is called
    // THEN expect it to return the overrides
    expect(getLocaleTextOverrides()).toEqual(givenOverrides);
  });

  test("should drop a locale whose overrides are not an object, logging an error", () => {
    // GIVEN one locale's overrides are not an object
    givenConfig(encode(JSON.stringify({ "es-ES": { "common.ok": "Vale" }, "en-US": "foo" })));
    // WHEN getLocaleTextOverrides is called
    // THEN expect only the valid locale to be returned
    expect(getLocaleTextOverrides()).toEqual({ "es-ES": { "common.ok": "Vale" } });
    // AND an error to have been logged
    expect(console.error).toHaveBeenCalledWith(
      new EnvError("FRONTEND_LOCALE_TEXT_OVERRIDES: the overrides of 'en-US' must be a JSON object")
    );
  });

  test.each([
    [
      "not valid JSON",
      "not-json",
      new EnvError("Error parsing FRONTEND_LOCALE_TEXT_OVERRIDES JSON", expect.any(Error)),
    ],
    ["a JSON array", JSON.stringify([]), new EnvError("FRONTEND_LOCALE_TEXT_OVERRIDES must be a JSON object")],
  ])(
    "should return an empty object and log an error when the FRONTEND_LOCALE_TEXT_OVERRIDES is %s",
    (_d, givenValue, expectedError) => {
      // GIVEN the FRONTEND_LOCALE_TEXT_OVERRIDES environment variable is invalid
      givenConfig(btoa(givenValue));
      // WHEN getLocaleTextOverrides is called
      // THEN expect it to return an empty object
      expect(getLocaleTextOverrides()).toEqual({});
      // AND an error to have been logged
      expect(console.error).toHaveBeenCalledWith(expectedError);
    }
  );
});

describe("FRONTEND_SPEECH_CONFIG Getter (getSpeechConfig) tests", () => {
  const givenConfig = (value: string | undefined) =>
    Object.defineProperty(window, "tabiyaConfig", {
      value: value === undefined ? {} : { FRONTEND_SPEECH_CONFIG: value },
      writable: true,
    });
  const expectedBothOff = {
    speechToText: { enabled: false, locales: [], maxRecordingSeconds: DEFAULT_MAX_RECORDING_SECONDS },
    textToSpeech: { enabled: false, locales: [], maxTextBytes: DEFAULT_MAX_TEXT_BYTES },
  };

  test.each([
    ["not set", undefined],
    ["empty", ""],
  ])("should turn both features off when the FRONTEND_SPEECH_CONFIG is %s", (_d, givenValue) => {
    // GIVEN the FRONTEND_SPEECH_CONFIG environment variable is not set
    givenConfig(givenValue === undefined ? undefined : btoa(givenValue));
    // AND no error has been logged so far
    (console.error as jest.Mock).mockClear();
    // WHEN getSpeechConfig is called
    // THEN expect both features to be off
    expect(getSpeechConfig()).toEqual(expectedBothOff);
    // AND no error to have been logged
    expect(console.error).not.toHaveBeenCalled();
  });

  test("should return the configured features, locales and limits", () => {
    // GIVEN voice input is on in two locales and read aloud is on in one
    const givenSpeechConfig = {
      speechToText: { enabled: true, locales: ["en-US", "sw-KE"], maxRecordingSeconds: 30 },
      textToSpeech: { enabled: true, locales: ["en-US"], maxTextBytes: 2000 },
    };
    givenConfig(btoa(JSON.stringify(givenSpeechConfig)));
    // WHEN getSpeechConfig is called
    // THEN expect the configured features, locales and limits
    expect(getSpeechConfig()).toEqual(givenSpeechConfig);
  });

  test("should turn one feature on without the other", () => {
    // GIVEN only read aloud is configured, without a text length
    const givenTextToSpeech = { enabled: true, locales: ["en-GB"] };
    givenConfig(btoa(JSON.stringify({ textToSpeech: givenTextToSpeech })));
    // WHEN getSpeechConfig is called
    const actualConfig = getSpeechConfig();
    // THEN expect voice input to be off
    expect(actualConfig.speechToText).toEqual(expectedBothOff.speechToText);
    // AND read aloud to be on, with the default text length
    expect(actualConfig.textToSpeech).toEqual({ ...givenTextToSpeech, maxTextBytes: DEFAULT_MAX_TEXT_BYTES });
  });

  test("should turn a feature off when it has no locale, and drop locales that are not strings", () => {
    // GIVEN voice input is on without a valid locale, and read aloud has one locale that is not a string
    const givenValidLocale = "en-US";
    givenConfig(
      btoa(
        JSON.stringify({
          speechToText: { enabled: true, locales: [42] },
          textToSpeech: { enabled: true, locales: [givenValidLocale, null] },
        })
      )
    );
    // WHEN getSpeechConfig is called
    const actualConfig = getSpeechConfig();
    // THEN expect voice input to be off
    expect(actualConfig.speechToText.enabled).toBe(false);
    // AND read aloud to keep only the valid locale
    expect(actualConfig.textToSpeech.locales).toEqual([givenValidLocale]);
  });

  test("should offer no locale when a feature is off", () => {
    // GIVEN voice input is off, but lists a locale
    givenConfig(btoa(JSON.stringify({ speechToText: { enabled: false, locales: ["en-US"] } })));
    // WHEN getSpeechConfig is called
    // THEN expect no locale to be offered
    expect(getSpeechConfig().speechToText).toEqual(expectedBothOff.speechToText);
  });

  test.each([
    ["zero", 0],
    ["negative", -5],
    ["not a whole number", 1.5],
    ["a string", "30"],
  ])("should use the default limits when they are %s", (_d, givenLimit) => {
    // GIVEN both features are on with invalid limits
    givenConfig(
      btoa(
        JSON.stringify({
          speechToText: { enabled: true, locales: ["en-US"], maxRecordingSeconds: givenLimit },
          textToSpeech: { enabled: true, locales: ["en-US"], maxTextBytes: givenLimit },
        })
      )
    );
    // WHEN getSpeechConfig is called
    const actualConfig = getSpeechConfig();
    // THEN expect the default limits
    expect(actualConfig.speechToText.maxRecordingSeconds).toBe(DEFAULT_MAX_RECORDING_SECONDS);
    expect(actualConfig.textToSpeech.maxTextBytes).toBe(DEFAULT_MAX_TEXT_BYTES);
  });

  test("should use the default text limit when it is shorter than the longest UTF-8 character", () => {
    // GIVEN read aloud is on with a text limit one byte shorter than the minimum
    givenConfig(
      btoa(
        JSON.stringify({
          textToSpeech: { enabled: true, locales: ["en-US"], maxTextBytes: MIN_MAX_TEXT_BYTES - 1 },
        })
      )
    );
    // WHEN getSpeechConfig is called
    // THEN expect the default text limit
    expect(getSpeechConfig().textToSpeech.maxTextBytes).toBe(DEFAULT_MAX_TEXT_BYTES);
  });

  test("should keep a text limit of exactly the minimum", () => {
    // GIVEN read aloud is on with the minimum text limit
    givenConfig(
      btoa(JSON.stringify({ textToSpeech: { enabled: true, locales: ["en-US"], maxTextBytes: MIN_MAX_TEXT_BYTES } }))
    );
    // WHEN getSpeechConfig is called
    // THEN expect that limit
    expect(getSpeechConfig().textToSpeech.maxTextBytes).toBe(MIN_MAX_TEXT_BYTES);
  });

  test.each([
    ["not valid JSON", "not-json", new EnvError("Error parsing FRONTEND_SPEECH_CONFIG JSON", expect.any(Error))],
    ["a JSON array", JSON.stringify([]), new EnvError("FRONTEND_SPEECH_CONFIG must be a JSON object")],
  ])(
    "should turn both features off and log an error when the FRONTEND_SPEECH_CONFIG is %s",
    (_d, givenValue, expectedError) => {
      // GIVEN the FRONTEND_SPEECH_CONFIG environment variable is invalid
      givenConfig(btoa(givenValue));
      // WHEN getSpeechConfig is called
      // THEN expect both features to be off
      expect(getSpeechConfig()).toEqual(expectedBothOff);
      // AND an error to have been logged
      expect(console.error).toHaveBeenCalledWith(expectedError);
    }
  );
});

describe("Ensure Required Environment Variables", () => {
  it("should log a warning if any required environment variable is not set", () => {
    // GIVEN a required environment variable is not set
    Object.defineProperty(window, "tabiyaConfig", {
      value: {},
      writable: true,
    });

    // WHEN ensureRequiredEnvVars is called
    ensureRequiredEnvVars();
    // THEN expect a warning to be logged
    requiredEnvVariables.forEach((key) => {
      expect(console.warn).toHaveBeenCalledWith(`Required environment variable ${key} is not set`);
    });
  });

  it("should not log a warning if all required environment variables are set", () => {
    jest.clearAllMocks();

    // GIVEN all required environment variables are set
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        FIREBASE_API_KEY: btoa("foo"),
        FIREBASE_AUTH_DOMAIN: btoa("foo"),
        BACKEND_URL: btoa("foo"),
        TARGET_ENVIRONMENT_NAME: btoa("foo"),
        SENSITIVE_PERSONAL_DATA_RSA_ENCRYPTION_KEY: btoa("foo"),
        SENSITIVE_PERSONAL_DATA_RSA_ENCRYPTION_KEY_ID: btoa("foo"),
        FRONTEND_SUPPORTED_LOCALES: btoa("[]"),
        FRONTEND_DEFAULT_LOCALE: btoa("en-US"),
      },
      writable: true,
    });

    // WHEN ensureRequiredEnvVars is called
    ensureRequiredEnvVars();

    // THEN expect no warning to be logged
    expect(console.warn).not.toHaveBeenCalled();
  });
});

describe("GLOBAL_COUNTRY_NAME Getter (getCountryName) tests", () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test("should return the default 'your country' and warn when GLOBAL_COUNTRY_NAME is not set", () => {
    // GIVEN the GLOBAL_COUNTRY_NAME environment variable is not set
    Object.defineProperty(window, "tabiyaConfig", {
      value: {},
      writable: true,
    });

    // WHEN getCountryName is called
    const actualCountryName = getCountryName();

    // THEN expect it to return the generic default
    expect(actualCountryName).toBe("your country");
    // AND expect a warning to have been logged
    expect(console.warn).toHaveBeenCalledWith("Country name not set, keeping the default");
  });

  test("should return the configured value when GLOBAL_COUNTRY_NAME is set", () => {
    // GIVEN the GLOBAL_COUNTRY_NAME environment variable is set to a base64 encoded value
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        GLOBAL_COUNTRY_NAME: btoa("Zambia"),
      },
      writable: true,
    });

    // WHEN getCountryName is called
    const actualCountryName = getCountryName();

    // THEN expect it to return the decoded value without warning
    expect(actualCountryName).toBe("Zambia");
    expect(console.warn).not.toHaveBeenCalled();
  });
});

describe("GLOBAL_PRODUCT_NAME Getter (getProductName) tests", () => {
  beforeEach(() => {
    jest.clearAllMocks();
  });

  test("should return the neutral product name and warn when GLOBAL_PRODUCT_NAME is not set", () => {
    // GIVEN the GLOBAL_PRODUCT_NAME environment variable is not set
    Object.defineProperty(window, "tabiyaConfig", {
      value: {},
      writable: true,
    });

    // WHEN getProductName is called
    const actualProductName = getProductName();

    // THEN expect the neutral product name, never a partner's
    expect(actualProductName).toBe(NEUTRAL_PRODUCT_NAME);
    expect(actualProductName).not.toMatch(/njila|njira/i);
    // AND expect a warning to have been logged
    expect(console.warn).toHaveBeenCalledWith("Product name not set, using the neutral default");
  });

  test("should return the configured value when GLOBAL_PRODUCT_NAME is set", () => {
    // GIVEN the GLOBAL_PRODUCT_NAME environment variable is set
    Object.defineProperty(window, "tabiyaConfig", {
      value: {
        GLOBAL_PRODUCT_NAME: btoa("Kazi Path"),
      },
      writable: true,
    });

    // WHEN getProductName is called
    const actualProductName = getProductName();

    // THEN expect the configured name without warning
    expect(actualProductName).toBe("Kazi Path");
    expect(console.warn).not.toHaveBeenCalled();
  });
});

describe("FRONTEND_CONTACT_EMAIL Getter (getContactHref) tests", () => {
  test.each([
    ["unset", {}, ""],
    ["empty", { FRONTEND_CONTACT_EMAIL: btoa("") }, ""],
    ["only spaces", { FRONTEND_CONTACT_EMAIL: btoa("   ") }, ""],
    ["an email address", { FRONTEND_CONTACT_EMAIL: btoa("help@kazi.example.org") }, "mailto:help@kazi.example.org"],
    ["a mailto link", { FRONTEND_CONTACT_EMAIL: btoa("mailto:help@kazi.example.org") }, "mailto:help@kazi.example.org"],
    ["a web page", { FRONTEND_CONTACT_EMAIL: btoa("https://kazi.example.org/help") }, "https://kazi.example.org/help"],
  ])("should return the expected link when the contact is %s", (_description, config, expectedHref) => {
    // GIVEN the FRONTEND_CONTACT_EMAIL environment variable is in the given state
    Object.defineProperty(window, "tabiyaConfig", {
      value: config,
      writable: true,
    });

    // WHEN getContactHref is called
    const actualHref = getContactHref();

    // THEN expect the expected link
    expect(actualHref).toBe(expectedHref);
  });
});

describe("FRONTEND_HIDE_PROGRAM_SKILLS Getter (getProgramSkillsVisibility) tests", () => {
  test.each([
    ["unset", {}, true],
    ["empty", { FRONTEND_HIDE_PROGRAM_SKILLS: btoa("") }, true],
    ["'false'", { FRONTEND_HIDE_PROGRAM_SKILLS: btoa("false") }, true],
    ["'true'", { FRONTEND_HIDE_PROGRAM_SKILLS: btoa("true") }, false],
    ["'TRUE' (case-insensitive)", { FRONTEND_HIDE_PROGRAM_SKILLS: btoa("TRUE") }, false],
    ["a non-boolean value", { FRONTEND_HIDE_PROGRAM_SKILLS: btoa("something") }, true],
  ])("should resolve visibility correctly when the flag is %s", (_description, config, expectedVisibility) => {
    // GIVEN the FRONTEND_HIDE_PROGRAM_SKILLS environment variable is in the given state
    Object.defineProperty(window, "tabiyaConfig", {
      value: config,
      writable: true,
    });

    // WHEN getProgramSkillsVisibility is called
    const actualVisibility = getProgramSkillsVisibility();

    // THEN expect it to reflect whether the section should be shown
    expect(actualVisibility).toBe(expectedVisibility);
  });
});
