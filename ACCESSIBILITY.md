# Accessibility Statement

## Commitment

The **Document Intelligence Platform** aims to provide an accessible, usable web interface aligned with **WCAG 2.1 Level AA** guidelines across desktop, tablet, and mobile devices.

## Implemented Practices

- **Semantic Structure & Landmarks:** Uses semantic HTML (`<main>`, `<header>`, `<nav>`, `<section>`) and descriptive `aria-label` attributes on interactive controls.
- **Responsive Layout:** Adapts fluidly across narrow mobile viewports and desktop screens without horizontal overflow or fixed-pixel clipping.
- **Keyboard & Focus Support:** All interactive controls (file upload, provider selection, chat input, history drawer, citation buttons, and feedback actions) are keyboard-accessible with visible focus rings.
- **Color Contrast:** Maintains high-contrast zinc/blue/emerald/amber palettes for text, badges, and status indicators.

## Supported Environments

Tested in modern Chromium-based browsers, Firefox, and mobile Safari/Chrome.

## Known Limitations

- Uploaded scanned PDFs or images without embedded text depend on OCR/Vision extraction quality before screen readers can consume the extracted answers.

## Reporting Accessibility Barriers

If you encounter an accessibility barrier, please open an issue on GitHub or email **dilipsahuop@gmail.com** with the page, browser, and assistive technology details.
