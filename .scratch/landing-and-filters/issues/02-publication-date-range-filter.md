# 02: Publication date range filter

**What to build:** A business user can narrow the tenders list to a **publication date** range with "From" and "To" date inputs in the filter bar. Both days are included, either can be left empty, and once either is set, tenders with no publication date are left out. If From is after To, the bar shows an inline error and does not search; the API rejects the same request with 422. The range is kept in the URL (`published_from`, `published_to`) and combines with Category and "Closing soon". See `.scratch/landing-and-filters/spec.md`.

**Blocked by:** 01 (Category filter and the filter bar)

**Status:** ready-for-human

- [x] `GET /tenders` accepts optional `published_from` and `published_to` ISO dates; `published_from` after `published_to` gives 422; an unreadable date gives 422
- [x] The filter value object carries both bounds; the Postgres lookup includes both days and excludes tenders with no publication date once either bound is set
- [x] API tests: both bounds, either bound alone, From after To rejected, bounds reach the lookup in the filter
- [x] Integration tests against real Postgres: inclusive bounds on both ends, open-ended ranges, a tender without a publication date excluded once a bound is set and included when none is, combination with category and closing soon
- [x] Two native date inputs in the filter bar, labelled From and To; values written to and read from the URL; changing either drops `page`; "Clear filters" clears them
- [x] From after To shows an inline error next to the inputs and the list is not fetched
- [ ] Operator's browser check recorded in Comments

## Comments

**2026-12-16, implementation (agent).** Code complete; only the operator's own browser check is still open.

- `test_tender_list_filters` and `test_tender_lookup` pass against a throwaway local Postgres with every migration applied (not the database in `.env`).
- Automated check in headless Chrome, with the real API and Postgres lookup over made-up tenders: typing, retyping and emptying dates by keyboard, URL round-trip, back/forward/reload, page dropped on change and range kept by the pager, Clear filters, combination with Category and "Closing soon", From after To (inline error, no request sent), and no horizontal overflow at 375px all behaved as specified.
- Unreadable dates in the page URL are ignored, as unknown categories are. Successive changes in one visit to a date input make one history entry, so Back skips the dates passed through while typing.
- Known and left as is: the API's date parsing also accepts a midnight datetime or Unix timestamp (`2026-06-01T00:00:00`, `1780272000`), not only `YYYY-MM-DD`.
