import { useEffect, useId, useRef, useState, type FocusEvent, type KeyboardEvent } from "react";

// Past this many, the button shows a count instead of the values.
const MAX_NAMED_VALUES = 2;

function buttonLabel(name: string, selected: readonly string[]): string {
  if (selected.length === 0) return name;
  if (selected.length > MAX_NAMED_VALUES) return `${name}: ${selected.length} selected`;
  return `${name}: ${selected.join(", ")}`;
}

// A button opening a checkbox list. Closes with Escape, on a click outside,
// and when focus moves out.
export function MultiSelect<T extends string>({
  name,
  options,
  selected,
  onChange,
}: {
  name: string;
  options: readonly T[];
  selected: readonly T[];
  // Receives the new selection, in the options' order.
  onChange: (selected: T[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    function closeOnOutsidePress(event: PointerEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    document.addEventListener("pointerdown", closeOnOutsidePress);
    return () => document.removeEventListener("pointerdown", closeOnOutsidePress);
  }, [open]);

  function handleKeyDown(event: KeyboardEvent) {
    if (event.key !== "Escape" || !open) return;
    setOpen(false);
    button.current?.focus();
  }

  function handleBlur(event: FocusEvent) {
    // Null when the press landed on something unfocusable, such as the
    // panel's padding; presses outside are handled above.
    const next = event.relatedTarget;
    if (next !== null && !root.current?.contains(next)) setOpen(false);
  }

  function toggle(option: T) {
    onChange(
      options.filter((other) => (other === option) !== selected.includes(other)),
    );
  }

  return (
    <div className="multi-select" ref={root} onKeyDown={handleKeyDown} onBlur={handleBlur}>
      <button
        ref={button}
        type="button"
        className="filter-toggle multi-select__button"
        data-active={selected.length > 0}
        aria-expanded={open}
        aria-controls={panelId}
        onClick={() => setOpen(!open)}
      >
        {buttonLabel(name, selected)}
        <svg width="12" height="7" viewBox="0 0 12 7" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="m1 1 5 5 5-5" />
        </svg>
      </button>
      <fieldset id={panelId} className="multi-select__panel" hidden={!open}>
        <legend className="visually-hidden">{name}</legend>
        {options.map((option) => (
          <label key={option} className="multi-select__option">
            <input
              type="checkbox"
              checked={selected.includes(option)}
              onChange={() => toggle(option)}
            />
            {option}
          </label>
        ))}
      </fieldset>
    </div>
  );
}
