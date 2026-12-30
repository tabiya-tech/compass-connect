import { getDarkLogoUrl, getLogoUrl } from "src/envService";
import { NEUTRAL_BRANDING_ASSETS } from "src/branding/neutralBranding";
import { getLightBackgroundLogoUrl } from "./brandLogos";

jest.mock("src/envService", () => ({
  getDarkLogoUrl: jest.fn(),
  getLogoUrl: jest.fn(),
}));

describe("getLightBackgroundLogoUrl", () => {
  test.each([
    ["the dark logo when it is set", "/kazi-dark.svg", "/kazi.svg", "/kazi-dark.svg"],
    ["the logo when only the logo is set", "", "/kazi.svg", "/kazi.svg"],
    ["the neutral logo when no logo is set", "", "", NEUTRAL_BRANDING_ASSETS.logo],
  ])("should return %s", (_description, givenDarkLogoUrl, givenLogoUrl, expectedUrl) => {
    // GIVEN the configured logos
    (getDarkLogoUrl as jest.Mock).mockReturnValue(givenDarkLogoUrl);
    (getLogoUrl as jest.Mock).mockReturnValue(givenLogoUrl);

    // WHEN the logo for light backgrounds is requested
    const actualUrl = getLightBackgroundLogoUrl();

    // THEN the expected logo is returned
    expect(actualUrl).toBe(expectedUrl);
  });
});
