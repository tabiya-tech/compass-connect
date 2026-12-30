import "src/_test_utilities/consoleMock";
import "src/_test_utilities/envServiceMock";

import React from "react";
import { render, screen } from "src/_test_utilities/test-utils";
import { routerPaths } from "src/app/routerPaths";
import { getContactHref, getPartnerLogos } from "src/envService";
import Footer, { DATA_TEST_ID } from "./Footer";

const givenPartnerLogo = { src: "/kazi-path-logo.svg", alt: "Kazi Path Logo", height: 28 };
const givenContactHref = "mailto:help@kazi.example.org";

describe("Footer", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (getPartnerLogos as jest.Mock).mockReturnValue([givenPartnerLogo]);
    (getContactHref as jest.Mock).mockReturnValue(givenContactHref);
  });

  test("should render the footer container, logos, links, and collaboration text", () => {
    // GIVEN the deployment has its own partner logo and contact
    // AND the Footer component
    const givenComponent = <Footer />;

    // WHEN the Footer is rendered
    render(givenComponent);

    // THEN the footer container is in the document
    const footerContainer = screen.getByTestId(DATA_TEST_ID.FOOTER_CONTAINER);
    expect(footerContainer).toBeInTheDocument();
    // AND the logo container is in the document
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_LOGOS_CONTAINER)).toBeInTheDocument();
    // AND the configured partner logo is displayed
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_PARTNER_LOGO(0))).toHaveAttribute("src", givenPartnerLogo.src);
    // AND the privacy link is in the document
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_PRIVACY_LINK)).toBeInTheDocument();
    // AND the term link is in the document
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_TERMS_LINK)).toBeInTheDocument();
    // AND the contact link is in the document
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_CONTACT_LINK)).toBeInTheDocument();
    // AND the collaboration section is in the document
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_COLLABORATION)).toBeInTheDocument();
    // AND to match the snapshot
    expect(footerContainer).toMatchSnapshot();
  });

  test("should open privacy, terms, and contact in a new tab via href", () => {
    render(<Footer />);
    const privacyHref = `${window.location.origin}/#${routerPaths.PRIVACY_POLICY}`;
    const termsHref = `${window.location.origin}/#${routerPaths.TERMS_OF_USE}`;

    const privacyLink = screen.getByTestId(DATA_TEST_ID.FOOTER_PRIVACY_LINK);
    const termsLink = screen.getByTestId(DATA_TEST_ID.FOOTER_TERMS_LINK);
    const contactLink = screen.getByTestId(DATA_TEST_ID.FOOTER_CONTACT_LINK);

    expect(privacyLink).toHaveAttribute("href", privacyHref);
    expect(privacyLink).toHaveAttribute("target", "_blank");
    expect(privacyLink).toHaveAttribute("rel", "noopener noreferrer");

    expect(termsLink).toHaveAttribute("href", termsHref);
    expect(termsLink).toHaveAttribute("target", "_blank");
    expect(termsLink).toHaveAttribute("rel", "noopener noreferrer");

    expect(contactLink).toHaveAttribute("href", givenContactHref);
    expect(contactLink).toHaveAttribute("target", "_blank");
    expect(contactLink).toHaveAttribute("rel", "noopener noreferrer");
  });

  test("should show no partner logos when the deployment has none", () => {
    // GIVEN the deployment has no partner logos
    (getPartnerLogos as jest.Mock).mockReturnValue([]);

    // WHEN the Footer is rendered
    render(<Footer />);

    // THEN no logo is shown, so no other partner's logos appear
    expect(screen.queryByTestId(DATA_TEST_ID.FOOTER_LOGOS_CONTAINER)).not.toBeInTheDocument();
    expect(screen.queryByRole("img")).not.toBeInTheDocument();
  });

  test("should hide the contact link when the deployment has no contact", () => {
    // GIVEN the deployment has no contact
    (getContactHref as jest.Mock).mockReturnValue("");

    // WHEN the Footer is rendered
    render(<Footer />);

    // THEN the contact link is not shown, so it never points to another deployment's contact
    expect(screen.queryByTestId(DATA_TEST_ID.FOOTER_CONTACT_LINK)).not.toBeInTheDocument();
    // AND the privacy and terms links are still shown
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_PRIVACY_LINK)).toBeInTheDocument();
    expect(screen.getByTestId(DATA_TEST_ID.FOOTER_TERMS_LINK)).toBeInTheDocument();
  });
});
