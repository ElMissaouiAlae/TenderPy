import { useId } from "react";
import { Link } from "react-router";

import { CATEGORIES, LOCATIONS, type TenderFilter } from "../api/client";
import { isDateRangeReversed } from "../tenderFilterParams";
import { DateInput } from "./DateInput";
import { MultiSelect } from "./MultiSelect";

// The filters above the tenders table.
export function TenderFilterBar({
  filter,
  onChange,
}: {
  filter: TenderFilter;
  // `replace` asks to overwrite the current history entry, not add one.
  onChange: (filter: TenderFilter, options?: { replace: boolean }) => void;
}) {
  const rangeErrorId = useId();
  const errorId = isDateRangeReversed(filter) ? rangeErrorId : undefined;

  return (
    <div className="filter-bar" role="group" aria-label="Filter tenders">
      <div
        className="date-range"
        role="group"
        aria-label="Publication date"
        title="Publication date, both days included"
      >
        <div className="date-range__inputs">
          <DateInput
            label="From"
            description="From publication date"
            value={filter.publishedFrom}
            errorId={errorId}
            onChange={(publishedFrom, options) => onChange({ ...filter, publishedFrom }, options)}
          />
          <DateInput
            label="To"
            description="To publication date"
            value={filter.publishedTo}
            errorId={errorId}
            onChange={(publishedTo, options) => onChange({ ...filter, publishedTo }, options)}
          />
        </div>
        {errorId && (
          <p id={errorId} className="date-range__error message--error" role="alert">
            From must not be after To.
          </p>
        )}
      </div>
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
