import { CATEGORIES, LOCATIONS, type TenderFilter } from "./api/client";

// Reads the tender list's filter from the page URL. Values the API would
// reject are ignored, so the bar always shows what the list is filtered by.
export function readTenderFilter(params: URLSearchParams): TenderFilter {
  const categories = params.getAll("category");
  const locations = params.getAll("location");
  return {
    categories: CATEGORIES.filter((category) => categories.includes(category)),
    locations: LOCATIONS.filter((location) => locations.includes(location)),
    closingSoon: params.get("closing_soon") === "1",
  };
}

// The page URL's parameters for a filter. They hold no page, so changing a
// filter starts again from page 1.
export function writeTenderFilter(filter: TenderFilter): URLSearchParams {
  const params = new URLSearchParams();
  for (const category of filter.categories) params.append("category", category);
  for (const location of filter.locations) params.append("location", location);
  if (filter.closingSoon) params.set("closing_soon", "1");
  return params;
}

export function isFiltered(filter: TenderFilter): boolean {
  return writeTenderFilter(filter).size > 0;
}
