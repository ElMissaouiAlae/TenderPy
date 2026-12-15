# Spec: Landing page and tender list filters

Status: ready-for-agent

## Problem Statement

A first-time visitor to TenderPy lands straight on the tender table (`/` redirects to `/tenders`), with nothing explaining what TenderPy is, what it can do, or that it costs nothing and needs no account. Once on the table, a business user can only narrow the list with "Closing soon": they cannot ask for "Travaux tenders in Fès published since the 1st", so they scroll through every discovered tender to find the ones that matter to them.

## Solution

Two things:

1. **A landing page at `/`**, in English, laid out after datao.ma's structure and feel (but none of its copy, images or branding): a hero with a real screenshot of the tenders page, live stats, three feature sections, an Insights section, a FAQ and a closing call to action. Every "Try for free" button takes the visitor straight to the tenders page: "Free. No account needed." No sign-up, no subscription, no pricing.
2. **A filter bar above the tenders table**, replacing today's toolbar: a **publication date** range, a **Category** multi-select, a **Location** multi-select, alongside the existing "Closing soon" toggle and a "Clear filters" link. Filters are applied by the API, kept in the URL, and combine with each other.

## User Stories

1. As a first-time visitor, I want `/` to explain what TenderPy is, so that I know whether it is worth my time before I click anything.
2. As a first-time visitor, I want a prominent "Try for free" button in the hero, so that I can start without hunting for a way in.
3. As a first-time visitor, I want "Try for free" to take me straight to the tenders page, so that I see real tenders immediately.
4. As a first-time visitor, I want to be told there is no account and no payment needed, so that I am not put off by a sign-up wall I expect to hit.
5. As a first-time visitor, I want never to be asked to sign up or log in, so that trying TenderPy costs me nothing.
6. As a first-time visitor, I want to see a real screenshot of the tenders page in the hero, so that I know what I am about to use.
7. As a first-time visitor, I want to see how many tenders are tracked, how many are open now, how many are new this week, and how many close within 14 days, so that I can judge how current the data is.
8. As a first-time visitor, I want those stats to be live from the database, so that they are honest even while the numbers are small.
9. As a first-time visitor, I want the stats section to still render the rest of the page if the stats fail to load, so that one failing request does not break the landing page.
10. As a first-time visitor, I want a section on searching and filtering tenders, so that I know I can narrow tenders to my trade and area.
11. As a first-time visitor, I want a section on downloading DCE archives, so that I know I can get a tender's consultation documents in one click.
12. As a first-time visitor, I want a section on asking questions about a tender's DCE files, so that I know I can get cited answers without reading every file.
13. As a first-time visitor, I want a section on Insights, so that I know I can see which tenders are closing soon, which are new, and who publishes the most.
14. As a first-time visitor, I want a FAQ, so that common questions (what it is, what it costs, where the data comes from, how fresh it is, whether I need an account) are answered without contacting anyone.
15. As a first-time visitor, I want a final "Try for free" call to action at the bottom, so that I can start once I have read the page.
16. As a first-time visitor on a phone, I want the landing page to read well at phone width, so that I can evaluate TenderPy on the go.
17. As a first-time visitor, I want the landing page to have no sidebar, so that it reads as a product page rather than the app.
18. As a business user inside the app, I want the TenderPy logo in the sidebar to take me back to the landing page, so that I can return to it.
19. As a returning business user, I want `/tenders` to stay reachable directly, so that my bookmarks keep working.
20. As a business user, I want a filter bar above the tenders table, so that the filters sit next to the list they narrow.
21. As a business user, I want to filter by a publication date range, so that I see only tenders published in the window I care about.
22. As a business user, I want to set only a "From" date, so that I can see everything published since a given day.
23. As a business user, I want to set only a "To" date, so that I can see everything published up to a given day.
24. As a business user, I want the From and To days to be included in the range, so that a tender published on either day is not missed.
25. As a business user, I want tenders with no publication date left out once I set a date, so that the range means what it says.
26. As a business user, I want the bar to tell me when From is after To and not search, so that I do not read an empty list as "no tenders".
27. As a business user, I want to filter by one or more categories (Travaux, Services, Fournitures), so that I only see tenders in my trade.
28. As a business user, I want picking several categories to show tenders in any of them, so that I can follow more than one trade at once.
29. As a business user, I want category matching to ignore case, so that a tender stored as "TRAVAUX" is still found under Travaux.
30. As a business user, I want to filter by one or more locations from a list of 18 cities, so that I only see tenders where I can work.
31. As a business user, I want picking several locations to show tenders in any of them, so that I can cover the cities I operate in.
32. As a business user, I want location matching to ignore case and accents, so that a tender stored as "FES" or "MEKNES" is found under Fès or Meknès.
33. As a business user, I want **nationwide tenders** to appear only when I have not picked a location, so that a location filter shows exactly the places I chose.
34. As a business user, I want different filters to combine (category AND location AND date range AND closing soon), so that I can narrow the list precisely.
35. As a business user, I want "Closing soon" to keep working with the new filters, so that I can see e.g. Travaux tenders in Rabat closing within 14 days.
36. As a business user, I want each filter's button to show what I picked ("Category: Travaux, Services", or "Location: 3 selected" when many), so that I can see the active filters at a glance.
37. As a business user, I want a "Clear filters" link, so that I can get back to every tender in one click.
38. As a business user, I want changing any filter to take me back to page 1, so that I do not land on an empty page past the end of the narrower list.
39. As a business user, I want the filters kept in the URL, so that I can bookmark or share a filtered list and the back button works.
40. As a business user, I want an empty filtered list to say that no tender matches the filters, so that I do not think the site is broken.
41. As a business user, I want the filter bar usable by keyboard and screen reader, so that the filters are accessible.
42. As a business user on a phone, I want the filter bar to wrap at phone width, so that every filter stays reachable.
43. As an API client, I want the tenders endpoint to accept the filters as query parameters, so that the UI and any other client filter the same way.
44. As an API client, I want an unknown category or location, or a From after To, rejected with a 422, so that a typo is not silently read as "no filter".

## Implementation Decisions

### Domain

- **Location**, not region: tenders are tagged with a city or province, never one of Morocco's 12 regions. Region filtering is out of scope (see `CONTEXT.md`).
- **Nationwide tender**: location `MAROC`. Excluded whenever any location is picked; included when none is.
- The date filter is on **publication date**. Deadlines stay covered by "Closing soon".

### Fixed filter lists

- **Category**: Travaux, Services, Fournitures. Matched against the stored category ignoring case and surrounding spacing.
- **Location**: the 12 region capitals (Tanger, Oujda, Fès, Rabat, Béni Mellal, Casablanca, Marrakech, Errachidia, Agadir, Guelmim, Laâyoune, Dakhla) plus Meknès, Kénitra, Tétouan, El Jadida, Nador, Safi. Displayed with accents. Matched against the whole stored location, ignoring case, surrounding spacing and accents. Tenders whose location is not one of these cities cannot be reached through the location filter; this is accepted.
- The API owns both lists and validates against them. The UI keeps a copy that mirrors the API's, in the same way `MAX_LIST_LIMIT` mirrors the API today. Neither list is derived from the database.
- Accent folding happens in SQL without a Postgres extension: both the stored value and each city are uppercased, trimmed and have accented letters translated to their plain form before comparing. This works on Aiven without enabling `unaccent`.

### API contract (`GET /tenders`)

- New query parameters, all optional and all combinable with `limit`, `offset` and `closing_soon`:
  - `category`, repeatable: one of the fixed categories.
  - `location`, repeatable: one of the fixed cities, given in its display spelling.
  - `published_from`, `published_to`: ISO dates, inclusive.
- Values inside one repeated parameter combine with OR; different parameters combine with AND.
- 422 when a category or location is not in its fixed list, or when `published_from` is after `published_to`.
- Ordering is unchanged: newest publication first, or nearest deadline first with `closing_soon`.
- The response shape is unchanged.

### Tender lookup

- `TenderLookup.list_tenders` takes one filter value object (categories, locations, published-from, published-to) next to the existing `closing_soon_at`, rather than four more loose arguments. An empty filter means "every tender", so existing callers keep their behaviour.
- `PostgresTenderLookup` turns the filter into SQL `WHERE` clauses; the in-memory test lookup records the filter it was given.

### UI

- Routing: `/` becomes the landing page, rendered outside the app layout (no sidebar). `/tenders`, `/tenders/:id` and `/insights` keep the app layout. The sidebar brand links to `/`.
- Landing page sections, top to bottom: hero (headline, subtitle, "Try for free", "Free. No account needed.", screenshot), live stats, three features (search and filter tenders; download DCE archives; ask questions about a tender's DCE files), Insights, FAQ (native disclosure elements), final call to action. Every "Try for free" is a plain link to `/tenders`.
- Live stats use the existing endpoints: coverage over all time for **tenders tracked**, coverage over all time with open-only for **open now**, the new-this-week list's length for **new this week**, and the sum of the closing-soon buckets for **closing within 14 days**. While loading or on error, each stat shows a dash and the rest of the page renders.
- Styling reuses the app's existing tokens and the Inter font, so the landing page and the app look like one product. No logos, testimonials or pricing.
- The hero screenshot is a real capture of the tenders page with the filter bar, saved as a static asset of the UI and given alt text.
- The filter bar replaces the tenders page toolbar. Category and Location are disclosure buttons opening a checkbox list; the button label shows the picked values, or a count past two. Date range is two native date inputs. "Closing soon" stays a toggle. "Clear filters" resets everything.
- URL parameters: `category` and `location` repeated, `published_from`, `published_to`, `closing_soon=1`, `page`. Any filter change drops `page`. The page reads its filters from the URL, so back/forward and shared links work.
- From after To: the bar shows an inline error and the list is not fetched.

## Testing Decisions

- Good tests check external behaviour only: what the HTTP endpoint accepts, rejects and returns, and which tenders the real database query returns for a given filter. They do not check how the SQL is built.
- **API** (`tests/test_api.py`, prior art: the existing list tests built on the in-memory tender lookup and the test client): repeated `category`/`location` and the date parameters reach the lookup as one filter; `closing_soon` still applies alongside them; unknown category, unknown location and From after To each give 422; no parameters gives an empty filter. No database.
- **Tender lookup** (`integration_tests/tender_lookup.py`, prior art: the existing lookup and closing-soon integration tests against real Postgres): OR within a filter, AND across filters; category matching ignores case; location matching ignores case and accents (`FES` → Fès, `MEKNES` → Meknès); a nationwide tender is returned with no location filter and never with one; both date bounds are inclusive; a tender with no publication date is excluded once either bound is set; filters combine with closing soon and keep its ordering.
- **UI**: no frontend test framework exists, and none is added. Each ticket records a browser check by the operator: filter bar behaviour and URL round-tripping, landing page sections at desktop and phone width, "Try for free" landing on `/tenders`, sidebar brand returning to `/`.
- Landing stats reuse endpoints that are already tested, so they need no new backend tests.

## Out of Scope

- Filtering by region (Morocco's 12 regions) or mapping cities to regions.
- Locations outside the 18 fixed cities, and deriving filter options from the database.
- Free-text search on the tender list.
- Accounts, sign-up, login, subscriptions, pricing or a paid tier.
- A French or Arabic landing page.
- Client logos, testimonials, a blog section, demo booking or email alerts.
- A total count of matching tenders on the list.

## Further Notes

- The database holds 7 tenders today, so the live stats will be small; that is accepted. Of those 7, 4 are nationwide and only 3 (Errachidia, Guelmim, Meknès) are reachable through the location filter.
- The landing page follows datao.ma's section rhythm, hero → stats → alternating feature blocks → FAQ → closing call to action, without copying its copy, imagery or branding.
