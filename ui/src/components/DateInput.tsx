import { useLayoutEffect, useRef } from "react";

import { isIsoDate } from "../dates";

// A labelled native date input. Reports a date once it is complete, or null
// once it is emptied, but nothing while a date is half typed. The input is
// uncontrolled: it reads as empty while one part is retyped, and writing that
// back to it would wipe the other parts.
export function DateInput({
  label,
  description,
  value,
  errorId,
  onChange,
}: {
  label: string;
  // The accessible name, which starts with the visible label.
  description: string;
  // ISO date, or null when empty.
  value: string | null;
  // Id of the error message about this input, when there is one.
  errorId?: string;
  // `replace` is true from the second date reported in one visit to the input:
  // typing "15" passes through "1", which shouldn't stay in the history.
  onChange: (value: string | null, options: { replace: boolean }) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const reportedThisVisit = useRef(false);

  function show(date: string | null) {
    input.current!.value = date ?? "";
  }

  // Follows the value when it changes elsewhere, e.g. "Clear filters" or back.
  useLayoutEffect(() => {
    if (input.current!.value !== (value ?? "")) show(value);
  }, [value]);

  // Reports what the input holds; false if that is not a date yet.
  function reportIfComplete(): boolean {
    const { value: typed, validity } = input.current!;
    if (validity.badInput || (typed !== "" && !isIsoDate(typed))) return false;
    if (typed !== (value ?? "")) {
      onChange(typed || null, { replace: reportedThisVisit.current });
      reportedThisVisit.current = true;
    }
    return true;
  }

  return (
    <label className="date-input">
      {label}
      <input
        ref={input}
        type="date"
        // Stops the year at four digits.
        max="9999-12-31"
        aria-label={description}
        aria-invalid={errorId !== undefined}
        aria-describedby={errorId}
        onChange={reportIfComplete}
        // Emptying the last part fires no change, so report again here. A date
        // left half typed goes back to the one the list is filtered by.
        onBlur={() => {
          if (!reportIfComplete()) show(value);
          reportedThisVisit.current = false;
        }}
      />
    </label>
  );
}
