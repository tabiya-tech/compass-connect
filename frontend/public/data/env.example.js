console.log("env.js loaded.....");
window.tabiyaConfig = {
  FIREBASE_API_KEY: btoa("Some API Key"),
  FIREBASE_AUTH_DOMAIN: btoa("someAuthDomain"), // auth domain. auth.<env-name>.<realm-name>.<base-domain-name>
  // Optional: only needed for the Remote Config / A/B testing experiments (Firebase console > Project settings > Web app)
  FIREBASE_PROJECT_ID: btoa(""),
  FIREBASE_APP_ID: btoa(""),
  FIREBASE_MEASUREMENT_ID: btoa(""),
  BACKEND_URL: btoa("https://foo.bar/api"),
  TARGET_ENVIRONMENT_NAME: btoa("local"),
  // The SENTRY_DSN variable is picked up by the Sentry SDK.
  // It's used for error tracking.
  FRONTEND_ENABLE_SENTRY: btoa("true"),
  FRONTEND_SENTRY_DSN: btoa("https://foo@bar.sentry.io/baz"),
  FRONTEND_SENTRY_CONFIG: btoa(
    JSON.stringify({
      tracesSampleRate: 1.0, //  Capture 100% of the transactions
      replaysSessionSampleRate: 0, // 0% of sessions will be replayed
      replaysOnErrorSampleRate: 1.0, // 100% of sessions with errors will be replayed
      replayIntegration: false, //  Turn off replay integration to reduce bundle size
      enableLogs: false, // Turn on/off sending logs to sentry
      levels: ["error"], //  Console levels that create Sentry issues. Keep to "error": warnings are not defects
      logLevels: ["error", "warn", "info"], //  Capture error, warn and info levels logs
    })
  ),
  // The FRONTEND_ENABLE_METRICS variable is picked up by the Metrics SDK.
  FRONTEND_ENABLE_METRICS: btoa("false"),
  FRONTEND_METRICS_CONFIG: btoa(
    JSON.stringify({
      flushIntervalMs: 15000, // Interval (in ms) at which metrics are flushed.
      events: {
        // Turn on/off specific events
        CV_DOWNLOADED: { enabled: true },
        DEMOGRAPHICS: { enabled: true },
        USER_LOCATION: { enabled: true },
        DEVICE_SPECIFICATION: { enabled: true },
        NETWORK_INFORMATION: { enabled: true },
        UI_INTERACTION: { enabled: true },
      },
    })
  ),

  SENSITIVE_PERSONAL_DATA_RSA_ENCRYPTION_KEY: btoa("sensitive-data-encryption-key"),
  SENSITIVE_PERSONAL_DATA_RSA_ENCRYPTION_KEY_ID: btoa("key_id"),

  // ################################################################
  // #       Sensitive Data Fields Configuration (Optional)
  // ################################################################
  FRONTEND_SENSITIVE_DATA_FIELDS: btoa(
    JSON.stringify({
      customName: {
        dataKey: "custom_name",
        type: "STRING",
        required: true,
        label: { "en-US": "Full Name", "es-ES": "Nombre Completo" },
        validation: {
          pattern: "^[\\p{L}\\s]{2,50}$",
          errorMessage: { "en-US": "Name must be 2-50 letters", "es-ES": "El nombre debe tener 2-50 letras" },
        },
      },
      customGender: {
        dataKey: "custom_gender",
        type: "ENUM",
        required: true,
        label: { "en-US": "Gender", "es-ES": "Género" },
        values: { "en-US": ["Male", "Female", "Other"], "es-ES": ["Hombre", "Mujer", "Otro"] },
      },
    })
  ),

  // ################################################################
  // #       Locales
  // ################################################################
  // Default locale (used as initial UI language if user preference not set)
  FRONTEND_DEFAULT_LOCALE: btoa("en-US"),
  FRONTEND_SUPPORTED_LOCALES: btoa(JSON.stringify(["en-US", "es-US"])),

  // ################################################################
  // #       Auth Settings.
  // ################################################################
  GLOBAL_DISABLE_LOGIN_CODE: btoa("false"),
  FRONTEND_DISABLE_REGISTRATION: btoa("false"),
  // Hide the registration code input field without disabling registration entirely
  GLOBAL_DISABLE_REGISTRATION_CODE: btoa("false"),
  FRONTEND_DISABLE_SOCIAL_AUTH: btoa("false"),
  FRONTEND_LOGIN_CODE: btoa("login_code"),
  FRONTEND_REGISTRATION_CODE: btoa("registration_code"),

  // CV Upload feature flag (optional, defaults to false if not set)
  GLOBAL_ENABLE_CV_UPLOAD: btoa("true"),

  // Voice input and read aloud (optional, both off if not set). Generated from the speech section of the config by
  // inject-config.py: the switches, the enabled locales and the limits the frontend applies.
  FRONTEND_SPEECH_CONFIG: btoa(
    JSON.stringify({
      speechToText: { enabled: false, locales: [], maxRecordingSeconds: 60 },
      textToSpeech: { enabled: false, locales: [], maxTextBytes: 7168 },
    })
  ),

  // Hides the program-skills section in 3 places: home dashboard sidebar, build your profile
  // chat sidebar, and (as "Education Skills") the profile page. Shown by default; "true" to hide.
  FRONTEND_HIDE_PROGRAM_SKILLS: btoa("false"),

  // Optional features settings.
  // ################################################################
  // #       Optional Features settings
  // ################################################################
  FRONTEND_FEATURES: btoa("{}"),
  // JSON array of the module ids to hide (their pages and the links to them), e.g. ["career_explorer", "job_matching"].
  // Ids: skills_discovery, career_explorer, job_readiness, knowledge_hub, job_matching, faq
  FRONTEND_DISABLED_MODULES: btoa(JSON.stringify([])),
  // Interface text overrides per locale, keyed like the translation files, e.g. { "es-ES": { "home.hero.headline1": "Descubramos" } }.
  // Values with non-ASCII characters (e.g. accents) need the btoa(unescape(encodeURIComponent(...))) wrapper, which
  // config/inject-config.py adds when needed: plain btoa fails on them.
  FRONTEND_LOCALE_TEXT_OVERRIDES: btoa(unescape(encodeURIComponent(JSON.stringify({})))),

  // ################################################################
  // #       Branding Settings
  // ################################################################
  GLOBAL_PRODUCT_NAME: btoa("Compass"),
  // Country name shown in user-facing dashboard copy (optional; defaults to "your country" if unset)
  GLOBAL_COUNTRY_NAME: btoa("Zambia"),
  FRONTEND_BROWSER_TAB_TITLE: btoa("Compass"),
  FRONTEND_META_DESCRIPTION: btoa(
    "Welcome to Compass! An AI-powered career assistant that helps jobseekers identify and showcase their skills."
  ),
  FRONTEND_SEO: btoa(
    JSON.stringify({
      name: "Compass",
      url: "https://www.example.org/compass",
      image: "https://www.example.org/assets/logo.svg",
      description:
        "Compass is an AI-powered career assistant that helps jobseekers discover and describe their skills.",
    })
  ),
  FRONTEND_LOGO_URL: btoa("/logo.svg"),
  FRONTEND_PARTNER_LOGOS: btoa(
    JSON.stringify([
      { src: "/world-bank-logo.svg", alt: "World Bank Group", height: 28 },
      { src: "/ministry-tech.png", alt: "Ministry of Technology and Science", height: 36 },
      { src: "/tabiya-logo.svg", alt: "Tabiya", height: 46 },
    ])
  ),
  FRONTEND_DARK_LOGO_URL: btoa("/njila-logo-dark.svg"),
  FRONTEND_FAVICON_URL: btoa("/favicon.svg"),
  FRONTEND_APP_ICON_URL: btoa("/compass.svg"),
  FRONTEND_CHAT_AVATAR_URL: btoa("/njila-logo-dark.svg"),
  FRONTEND_FAQ_TUTORIAL_VIDEO_URL: btoa("https://player.vimeo.com/video/1193881841?h=8ee6f6190d&title=0&byline=0&portrait=0"),
  FRONTEND_ILLUSTRATIONS: btoa(
    JSON.stringify({
      loginHero: "/climber.svg",
      loginFeature1: "/conversation.svg",
      loginFeature2: "/resume.svg",
      loginFeature3: "/runner.svg",
      homeHero: "/path.svg",
      careerReadinessHero: "/thinkers.svg",
      authShapesBackground: "/Shapes.svg",
      dashboardShapesBackground: "",
      homeHeroIllustrationPosition: "", // "edge" or "center"
    })
  ),
  // Override platform colours and fonts — see src/styles/variables.css for all available keys.
  // Colour values are RGB triplets, e.g. "10 92 74". Font values are full CSS font-family strings, e.g. "\"Roboto\", sans-serif".
  FRONTEND_THEME_CSS_VARIABLES: btoa(
    JSON.stringify({
      "brand-primary": "0 255 145",
      "brand-primary-light": "51 255 167",
      "brand-primary-dark": "0 178 101",
      "brand-primary-contrast-text": "0 0 0",
      "brand-secondary": "30 113 102",
      "brand-secondary-light": "77 154 143",
      "brand-secondary-dark": "21 79 71",
      "brand-secondary-contrast-text": "0 0 0",
      "text-primary": "0 33 71",
      "text-secondary": "65 64 61",
      "text-accent": "38 94 167",
      "font-heading": "\"Bricolage Grotesque\", sans-serif",
      "font-body": "\"Plus Jakarta Sans\", sans-serif",
    })
  ),
  // ################################################################
  // #       Analytics / Google Tag Manager
  // ################################################################
  FRONTEND_GTM_ENABLED: btoa("true"),
  FRONTEND_GTM_CONTAINER_ID: btoa("GTM-XXXXXXX"),

  FRONTEND_SKILLS_REPORT_OUTPUT_CONFIG: btoa(
    JSON.stringify({
      logos: [
        {
          url: "/logo.png",
          docxStyles: {
            width: 250,
            height: 62,
          },
          pdfStyles: {
            height: 46,
          },
        },
        {
          url: "/oxford-logo.png",
          docxStyles: {
            width: 200,
            height: 58,
          },
          pdfStyles: {
            height: 42,
          },
        },
      ],
      downloadFormats: ["DOCX", "PDF"],
      report: {
        summary: {
          show: true,
        },
        experienceDetails: {
          title: true,
          summary: true,
          location: true,
          dateRange: true,
          companyName: true,
        },
      },
    })
  ),
};
