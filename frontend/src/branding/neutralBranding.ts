/**
 * The plain look used for any branding a deployment does not provide.
 *
 * Every fallback points to the neutral Compass Connect identity, never to a partner's name, logo or contact, so a
 * deployment that leaves a branding setting out never shows another partner's branding.
 */
export const NEUTRAL_PRODUCT_NAME = "Compass Connect";

export const NEUTRAL_BRANDING_ASSETS = {
  /** logo for light backgrounds, used wherever the dark logo, the logo or the app icon is not set */
  logo: `${process.env.PUBLIC_URL}/compass-connect-logo-dark.svg`,
  /** logo for dark backgrounds, used in the navigation bar when the app icon is not set */
  logoOnDarkBackground: `${process.env.PUBLIC_URL}/compass-connect-logo-light.svg`,
  /** browser tab icon */
  favicon: `${process.env.PUBLIC_URL}/compass-connect-favicon.svg`,
  /** avatar of the AI assistant in the chat */
  chatAvatar: `${process.env.PUBLIC_URL}/compass-connect-chat-avatar.svg`,
};
