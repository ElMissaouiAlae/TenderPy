# 05: Hero screenshot

**What to build:** The landing page hero shows a real screenshot of the tenders page with the full filter bar (date range, Category, Location, Closing soon), so a first-time visitor sees what they are about to use before clicking "Try for free". See `.scratch/landing-and-filters/spec.md`.

**Blocked by:** 02 (Publication date range filter), 03 (Location filter), 04 (Landing page)

**Status:** ready-for-human

- [x] A capture of the tenders page from the running app, with the filter bar visible and real tenders in the table, saved as a static asset of the UI
- [x] The hero shows it with descriptive alt text, scaled to fit at desktop and phone width without layout shift (explicit width and height)
- [ ] Operator's browser check recorded in Comments

## Comments

**2026-12-16, implementation (agent).** Code complete; only the operator's own browser check is still open.

- The asset is `ui/src/assets/tenders-page.webp` (150 kB): `/tenders` in the running app with its real tenders and no filter set, captured in headless Chrome at 1280x800 and 2x scale. To refresh it, recapture at the same size.
- Checked in headless Chrome against the production build, at 1280px and 390px: the image fits the content width with no horizontal overflow, and the section below it sits at the same position whether the image loads or is blocked, so loading it shifts nothing.
- The date inputs read `mm/dd/yyyy` because they follow the capturing browser's locale. The tenders shown had deadlines in early November 2026, already past at capture time.
