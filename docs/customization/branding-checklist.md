# Branding Checklist

What a programme manager provides so the deployment carries the programme's identity. Hand the completed list to
the IT admin, who applies it as described in [Branding](branding.md) and [Applying Changes](applying-changes.md).

Anything left out falls back to a neutral look (see [When Something Is Missing](branding.md#when-something-is-missing)).

## Names and Texts

| Item | Format | Setting |
|---|---|---|
| Programme name | plain text, e.g. "Kazi Path" | `branding.appName` |
| Country | plain text, e.g. "Kenya" | `branding.country` |
| Browser tab title | plain text, usually the programme name | `branding.browserTabTitle` |
| Search engine description | one or two sentences | `branding.metaDescription` |
| Public address and sharing image | the site's URL, and the URL of an image shown when the site is shared | `branding.seo` |
| Contact | an email address, or the address of a contact web page | `branding.contactEmail` |

## Images

Send each image as SVG (preferred) or PNG with a transparent background. Images can also be hosted elsewhere and given
as full URLs.

| Item | Size and format | Setting |
|---|---|---|
| Logo | wide logo, readable at 28 px tall; SVG or PNG | `branding.assets.logo` |
| Logo for light backgrounds | the same logo in a dark color, for the sign-in, consent and legal pages | `branding.assets.darkLogo` |
| App icon | shown 28 px tall in the navigation bar, and as the icon when the site is added to an iPhone's home screen (the installed app's own icon and name are in `frontend/public/manifest.json`, which needs a code change) | `branding.assets.appIcon` |
| Favicon | square, at least 32 × 32 px; SVG or PNG | `branding.assets.favicon` |
| Chat avatar | square, at least 88 × 88 px, shown as a 44 px circle next to the assistant's messages | `branding.assets.chatAvatar` |
| Partner logos (footer) | one file per partner, with the partner's name; shown 36 px tall unless a height is given | `branding.partnerLogos` |
| Skills report logos | PNG or SVG, with the width and height to use in the DOCX and the height in the PDF | `skillsReport.logos` |
| Page illustrations (optional) | SVG or PNG for the sign-in, home and Career Readiness pages | `branding.illustrations` |

## Colors and Fonts

| Item | Format | Setting |
|---|---|---|
| Main color | RGB values, e.g. `0 255 145` (from `#00FF91`) | `branding.theme` `brand-primary` |
| Accent color | RGB values | `branding.theme` `brand-accent` |
| Other brand colors (optional) | RGB values, with their `-light`, `-dark` and `-contrast-text` variants; a variant left out keeps the built-in value | `branding.theme` |
| Fonts (optional) | CSS font families for headings and body text, e.g. `"Plus Jakarta Sans", sans-serif` | `branding.theme` `font-heading`, `font-body` |

Check that text on the chosen colors meets WCAG AA contrast (4.5 : 1 for body text).

## Legal Documents

| Item | Format | Where |
|---|---|---|
| Privacy policy | Markdown | needs a code change, see [Legal Documents](branding.md#legal-documents) |
| Terms of use | Markdown | needs a code change, see [Legal Documents](branding.md#legal-documents) |
