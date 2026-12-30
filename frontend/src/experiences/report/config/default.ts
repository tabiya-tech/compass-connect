import { DownloadFormat, SkillsReportOutputConfig } from "./types";

export const defaultSkillsReportOutputConfig: SkillsReportOutputConfig = {
  // no logo unless the deployment configures its own, so a report never carries another partner's logo
  logos: [],
  downloadFormats: [DownloadFormat.DOCX, DownloadFormat.PDF],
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
};
