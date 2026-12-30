import fs from "fs";
import path from "path";
import { NEUTRAL_BRANDING_ASSETS, NEUTRAL_PRODUCT_NAME } from "./neutralBranding";

describe("neutral branding", () => {
  const partnerNames = /njila|njira|world-bank|ministry|oxford|tabiya/i;

  test("should name no partner", () => {
    // GIVEN the neutral branding
    // THEN neither its name nor its files name a partner
    expect(NEUTRAL_PRODUCT_NAME).not.toMatch(partnerNames);
    Object.values(NEUTRAL_BRANDING_ASSETS).forEach((asset) => expect(asset).not.toMatch(partnerNames));
  });

  test.each(Object.entries(NEUTRAL_BRANDING_ASSETS))("should ship the %s file in the public folder", (_name, asset) => {
    // GIVEN a neutral asset
    // WHEN looking for its file in the public folder
    const actualPath = path.join(__dirname, "..", "..", "public", path.basename(asset));

    // THEN the file exists
    expect(fs.existsSync(actualPath)).toBe(true);
  });
});
