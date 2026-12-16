import { Link } from "react-router";

import { CATEGORIES, LOCATIONS, type TenderFilter } from "../api/client";
import { MultiSelect } from "./MultiSelect";

// The filters above the tenders table.
export function TenderFilterBar({
  filter,
  onChange,
}: {
  filter: TenderFilter;
  onChange: (filter: TenderFilter) => void;
}) {
  return (
    <div className="filter-bar" role="group" aria-label="Filter tenders">
      <MultiSelect
        name="Category"
        options={CATEGORIES}
        selected={filter.categories}
        onChange={(categories) => onChange({ ...filter, categories })}
      />
      <MultiSelect
        name="Location"
        options={LOCATIONS}
        selected={filter.locations}
        onChange={(locations) => onChange({ ...filter, locations })}
      />
      <button
        type="button"
        className="filter-toggle"
        aria-pressed={filter.closingSoon}
        title="Open tenders closing within 14 days, nearest deadline first"
        onClick={() => onChange({ ...filter, closingSoon: !filter.closingSoon })}
      >
        Closing soon
      </button>
      {/* Every filter lives in the URL, so the bare page has none. */}
      <Link to="/tenders" className="filter-bar__clear">
        Clear filters
      </Link>
    </div>
  );
}
