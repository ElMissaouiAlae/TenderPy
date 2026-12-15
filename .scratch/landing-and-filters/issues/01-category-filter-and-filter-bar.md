# 01: Category filter and the filter bar

**What to build:** A business user on the tenders page sees a filter bar above the table, replacing today's toolbar. It has a **Category** multi-select (Travaux, Services, Fournitures), the existing "Closing soon" toggle, and a "Clear filters" link. Picking one or more categories narrows the list to tenders in any of them, combined with "Closing soon" when that is on. The choices live in the URL (`?category=Travaux&category=Services`), so bookmarks, shared links and back/forward work, and changing any filter goes back to page 1. The API applies the filter, so pagination stays correct. This ticket also lays the groundwork the other filters plug into: one filter value object passed to the tender lookup. See `.scratch/landing-and-filters/spec.md`.

**Blocked by:** None (can start immediately)

**Status:** ready-for-human

- [x] `GET /tenders` accepts a repeatable `category` parameter, limited to Travaux, Services and Fournitures; any other value gives 422
- [x] The tender lookup's list method takes one filter value object (categories now; locations and publication date bounds added by tickets 02 and 03) next to `closing_soon_at`; an empty filter returns every tender, so existing behaviour is unchanged
- [x] The Postgres lookup matches category ignoring case and surrounding spacing; several categories combine with OR; the filter combines with closing soon and keeps each mode's ordering
- [x] API tests: repeated `category` reaches the lookup as one filter; `closing_soon` still applies alongside it; an unknown category gives 422; no parameters gives an empty filter
- [x] Integration tests against real Postgres: OR across categories, case-insensitive matching, combination with closing soon
- [x] The UI client sends the categories, and its category list mirrors the API's
- [x] The filter bar replaces the toolbar: a Category disclosure button opening a checkbox list, labelled with the picked values ("Category: Travaux, Services"), or a count past two; "Closing soon" toggle; "Clear filters" link that resets every filter
- [x] Filters are read from and written to the URL; any filter change drops `page`
- [x] An empty filtered list says that no tender matches the filters
- [x] The filter bar works by keyboard (open, tick, close with Escape) and wraps at phone width
- [ ] Operator's browser check recorded in Comments: filtering, URL round-trip, back button, Clear filters, phone width

## Comments

**2026-12-15, implementation (agent).** Code complete. Still open:

- The Postgres integration test (`test_tender_list_filters` in `integration_tests/tender_lookup.py`) is written but has not been run: no local database was available, and it was not run against the one in `.env`. Only the generated SQL was inspected.
- The operator's own browser check.

Automated browser check in headless Chrome, with the real API over made-up in-memory tenders: filtering, label and count past two, page dropped on filter change and kept by the pager, back/forward/reload, Clear filters, empty-list message, keyboard (open, tick, Escape returns focus to the button), and no horizontal overflow at 375px all behaved as specified. Category values in the URL that the API doesn't know are ignored by the page.

**2026-12-15, Postgres integration test (agent).** `test_tender_list_filters` and `test_tender_lookup` pass against a throwaway local Postgres with every migration applied (not the database in `.env`). Only the operator's browser check is still open.
