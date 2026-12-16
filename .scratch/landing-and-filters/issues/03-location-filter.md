# 03: Location filter

**What to build:** A business user can narrow the tenders list to one or more **locations** from a fixed list of 18 cities: the 12 region capitals (Tanger, Oujda, Fès, Rabat, Béni Mellal, Casablanca, Marrakech, Errachidia, Agadir, Guelmim, Laâyoune, Dakhla) plus Meknès, Kénitra, Tétouan, El Jadida, Nador and Safi. Several cities combine with OR. Matching ignores case, surrounding spacing and accents, so a tender stored as `FES` or `MEKNES` is found under Fès or Meknès. **Nationwide tenders** (`MAROC`) show up only when no location is picked. The choice is kept in the URL (`?location=Fès&location=Rabat`) and combines with the other filters. See `.scratch/landing-and-filters/spec.md` and `CONTEXT.md`.

**Blocked by:** 01 (Category filter and the filter bar)

**Status:** ready-for-human

- [x] `GET /tenders` accepts a repeatable `location` parameter, limited to the 18 cities in their display spelling; any other value gives 422
- [x] The filter value object carries locations; the Postgres lookup compares the whole stored location to each city after uppercasing, trimming and translating accented letters to plain ones in SQL, with no Postgres extension
- [x] API tests: repeated `location` reaches the lookup as one filter; an unknown location gives 422
- [x] Integration tests against real Postgres: `FES` matches Fès and `MEKNES` matches Meknès; OR across cities; a nationwide tender is returned with no location filter and never with one; a location that only contains a city name (e.g. "Province de Fès") does not match; combination with category, date range and closing soon
- [x] The UI client sends the locations, and its city list mirrors the API's
- [x] A Location disclosure button with a checkbox list in the filter bar, labelled like Category ("Location: 3 selected" past two); written to and read from the URL; changing it drops `page`; "Clear filters" clears it
- [ ] Operator's browser check recorded in Comments

## Comments

**2026-12-16, implementation (agent).** Code complete on `feat/location-filter`, built alongside ticket 02. Still open:

- The integration test for location combined with the publication date range, which needs ticket 02's filter. Every other listed case is in `test_tender_location_filter` and passes against a throwaway local Postgres with every migration applied (not the database in `.env`).
- The operator's own browser check.

Automated browser check in headless Chrome, with the real API over the throwaway Postgres and made-up tenders: filtering by one and several cities, label and count past two, `page` dropped on a filter change and kept by the pager, reload and back, combination with Closing soon, Clear filters, Escape returning focus to the button, unknown cities in the URL ignored, and no horizontal overflow at 375px all behaved as specified. The checkbox panel now scrolls past 360px, since 18 cities are taller than most screens.

**2026-12-16, merge with ticket 02 (agent).** The integration test now also covers location with the publication date range, and with every filter at once. Only the operator's browser check is still open.
