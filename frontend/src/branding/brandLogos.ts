import { getDarkLogoUrl, getLogoUrl } from "src/envService";
import { NEUTRAL_BRANDING_ASSETS } from "src/branding/neutralBranding";

/**
 * The logo to show on light backgrounds (sign-in, consent and legal pages): the dark logo, else the logo, else the
 * neutral logo, so a deployment without logos never shows another partner's.
 */
export const getLightBackgroundLogoUrl = (): string =>
  getDarkLogoUrl() || getLogoUrl() || NEUTRAL_BRANDING_ASSETS.logo;
