# 02: Publication date range filter

**What to build:** A business user can narrow the tenders list to a **publication date** range with "From" and "To" date inputs in the filter bar. Both days are included, either can be left empty, and once either is set, tenders with no publication date are left out. If From is after To, the bar shows an inline error and does not search; the API rejects the same request with 422. The range is kept in the URL (`published_from`, `published_to`) and combines with Category and "Closing soon". See `.scratch/landing-and-filters/spec.md`.

**Blocked by:** 01 (Category filter and the filter bar)

**Status:** ready-for-agent

- [ ] `GET /tenders` accepts optional `published_from` and `published_to` ISO dates; `published_from` after `published_to` gives 422; an unreadable date gives 422
- [ ] The filter value object carries both bounds; the Postgres lookup includes both days and excludes tenders with no publication date once either bound is set
- [ ] API tests: both bounds, either bound alone, From after To rejected, bounds reach the lookup in the filter
- [ ] Integration tests against real Postgres: inclusive bounds on both ends, open-ended ranges, a tender without a publication date excluded once a bound is set and included when none is, combination with category and closing soon
- [ ] Two native date inputs in the filter bar, labelled From and To; values written to and read from the URL; changing either drops `page`; "Clear filters" clears them
- [ ] From after To shows an inline error next to the inputs and the list is not fetched
- [ ] Operator's browser check recorded in Comments
