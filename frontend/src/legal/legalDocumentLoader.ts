import { getPartnerFiles, getProductName } from "src/envService";
import { parseYamlFrontmatter } from "src/utils/parseYamlFrontmatter";

import privacyPolicyMd from "!!raw-loader!./documents/privacy-policy.md";
import termsOfUseMd from "!!raw-loader!./documents/terms-of-use.md";
import privacyPolicyNjiraMd from "!!raw-loader!./documents/privacy-policy-njira.md";
import termsOfUseNjiraMd from "!!raw-loader!./documents/terms-of-use-njira.md";
import privacyPolicyCompassConnectMd from "!!raw-loader!./documents/privacy-policy-compass-connect.md";
import termsOfUseCompassConnectMd from "!!raw-loader!./documents/terms-of-use-compass-connect.md";

export type LegalDocumentVariant = "privacy" | "terms";

export interface LegalDocument {
  title: string;
  markdown: string;
}

const documentsByProductName: Record<string, Record<LegalDocumentVariant, string>> = {
  njila: { privacy: privacyPolicyMd, terms: termsOfUseMd },
  njira: { privacy: privacyPolicyNjiraMd, terms: termsOfUseNjiraMd },
  "compass connect": { privacy: privacyPolicyCompassConnectMd, terms: termsOfUseCompassConnectMd },
};

const partnerFileByVariant: Record<LegalDocumentVariant, string> = {
  privacy: "legal/privacy-policy.md",
  terms: "legal/terms-of-use.md",
};

const parseLegalDocument = (raw: string): LegalDocument => {
  const { data, content } = parseYamlFrontmatter(raw);
  return {
    title: data.title,
    markdown: content.trimStart(),
  };
};

const getBundledLegalDocument = (variant: LegalDocumentVariant): LegalDocument => {
  const key = getProductName().toLowerCase();
  const registry = documentsByProductName[key] ?? documentsByProductName["njila"];
  return parseLegalDocument(registry[variant]);
};

/**
 * The legal document of this deployment: the partner package's when it has one, otherwise the bundled one.
 *
 * @throws when the partner package has the document but it cannot be loaded. Showing the bundled document instead would
 * present another organization's policy as the partner's.
 */
export const loadLegalDocument = async (variant: LegalDocumentVariant): Promise<LegalDocument> => {
  const partnerFile = partnerFileByVariant[variant];
  if (!getPartnerFiles().includes(partnerFile)) {
    return getBundledLegalDocument(variant);
  }

  const response = await fetch(`${process.env.PUBLIC_URL}/partner/${partnerFile}`);
  if (!response.ok) {
    throw new Error(`Failed to load the partner's legal document ${partnerFile}: ${response.status}`);
  }
  return parseLegalDocument(await response.text());
};
