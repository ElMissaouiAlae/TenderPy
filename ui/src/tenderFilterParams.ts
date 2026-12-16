import { CATEGORIES, LOCATIONS, type TenderFilter } from "./api/client";
import { isIsoDate } from "./dates";

function readDate(params: URLSearchParams, name: string): string | null {
  const value = params.get(name);
  return value !== null && isIsoDate(value) ? value : null;
}

// Reads the tender list's filter from the page URL. Values the API would
// reject are ignored, so the bar always shows what the list is filtered by.
// A From after To is kept, for the bar to point out.
export function readTenderFilter(params: URLSearchParams): TenderFilter {
  const categories = params.getAll("category");
  const locations = params.getAll("location");
  return {
    categories: CATEGORIES.filter((category) => categories.includes(category)),
    locations: LOCATIONS.filter((location) => locations.includes(location)),
    publishedFrom: readDate(params, "published_from"),
    publishedTo: readDate(params, "published_to"),
    closingSoon: params.get("closing_soon") === "1",
  };
}

// The page URL's parameters for a filter. They hold no page, so changing a
// filter starts again from page 1.
export function writeTenderFilter(filter: TenderFilter): URLSearchParams {
  const params = new URLSearchParams();
  for (const category of filter.categories) params.append("category", category);
  for (const location of filter.locations) params.append("location", location);
  if (filter.publishedFrom) params.set("published_from", filter.publishedFrom);
  if (filter.publishedTo) params.set("published_to", filter.publishedTo);
  if (filter.closingSoon) params.set("closing_soon", "1");
  return params;
}

// Whether From is after To, which the API rejects. ISO dates sort as text.
export function isDateRangeReversed({ publishedFrom, publishedTo }: TenderFilter): boolean {
  return publishedFrom !== null && publishedTo !== null && publishedFrom > publishedTo;
}

export function isFiltered(filter: TenderFilter): boolean {
  return writeTenderFilter(filter).size > 0;
}
