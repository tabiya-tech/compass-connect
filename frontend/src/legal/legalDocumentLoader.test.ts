import "src/_test_utilities/consoleMock";

import { getPartnerFiles, getProductName } from "src/envService";
import { loadLegalDocument } from "./legalDocumentLoader";

jest.mock("src/envService", () => ({
  getPartnerFiles: jest.fn(() => []),
  getProductName: jest.fn(() => "Compass Connect"),
}));

describe("legalDocumentLoader", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    global.fetch = jest.fn();
    (getProductName as jest.Mock).mockReturnValue("Compass Connect");
    (getPartnerFiles as jest.Mock).mockReturnValue([]);
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  test("should return the bundled document when the deployment has no partner package", async () => {
    // GIVEN a deployment without a partner package
    // WHEN a legal document is loaded
    const actualDocument = await loadLegalDocument("privacy");

    // THEN expect the bundled document
    expect(actualDocument.title).not.toBe("");
    expect(actualDocument.markdown).not.toBe("");
    // AND expect nothing to be fetched
    expect(global.fetch).not.toHaveBeenCalled();
  });

  test("should return the partner's document when the partner package has it", async () => {
    // GIVEN a partner package with a privacy policy
    (getPartnerFiles as jest.Mock).mockReturnValue(["branding/logo.svg", "legal/privacy-policy.md"]);
    (global.fetch as jest.Mock).mockResolvedValue({
      ok: true,
      text: async () => '---\ntitle: "Partner policy"\n---\n\nPartner text',
    });

    // WHEN the privacy policy is loaded
    const actualDocument = await loadLegalDocument("privacy");

    // THEN expect the partner's document
    expect(actualDocument).toEqual({ title: "Partner policy", markdown: "Partner text" });
    // AND expect it to come from the partner package
    expect(global.fetch).toHaveBeenCalledWith(expect.stringMatching(/\/partner\/legal\/privacy-policy\.md$/));
  });

  test("should throw instead of showing the bundled document when the partner's document cannot be loaded", async () => {
    // GIVEN a partner package with terms of use that cannot be loaded
    (getPartnerFiles as jest.Mock).mockReturnValue(["legal/terms-of-use.md"]);
    (global.fetch as jest.Mock).mockResolvedValue({ ok: false, status: 503 });

    // WHEN the terms of use are loaded
    // THEN expect an error
    await expect(loadLegalDocument("terms")).rejects.toThrow("503");
  });
});
