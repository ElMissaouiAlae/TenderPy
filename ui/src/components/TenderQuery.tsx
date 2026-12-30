import { useEffect, useRef, useState, type ReactNode } from "react";

import {
  ApiError,
  askTender,
  MAX_QUERY_LENGTH,
  type SearchHit,
  type TenderAnswer,
  type TenderKey,
} from "../api/client";

type State =
  | { kind: "idle" }
  | { kind: "asking" }
  | { kind: "answered"; answer: TenderAnswer }
  | { kind: "error"; message: string };

// Plain messages for the errors a dashboard user can act on (wait, or come
// back later); anything else points at the API.
function errorMessage(error: unknown): string {
  if (error instanceof ApiError && error.status === 429) {
    return "The daily query limit is reached. Try again tomorrow.";
  }
  if (error instanceof ApiError && error.status === 404) {
    return "This tender was not found. Reload the page and try again.";
  }
  if (error instanceof ApiError && error.status === 503) {
    return "Search is unavailable right now. Try again later.";
  }
  return "Could not get an answer. Check that the API is running and try again.";
}

function searchHitId(rank: number): string {
  return `search-hit-${rank}`;
}

// Text with each [n] that cites a search hit linked to it.
function withCitations(text: string, cited: Set<number>, key: string): ReactNode[] {
  // split with a capturing group keeps the numbers at the odd indices.
  const parts = text.split(/\[(\d+)\]/);
  return parts.map((part, index) => {
    if (index % 2 === 0) return part;
    const rank = Number(part);
    if (!cited.has(rank)) return `[${part}]`;
    return (
      <a key={`${key}-${index}`} className="citation" href={`#${searchHitId(rank)}`}>
        [{rank}]
      </a>
    );
  });
}

// The answer text, with the model's **markdown bold** shown as bold and its
// citations linked.
function AnswerText({ text, cited }: { text: string; cited: Set<number> }) {
  // split with a capturing group keeps the bold runs at the odd indices.
  const parts = text.split(/\*\*(.+?)\*\*/s);
  const content: ReactNode[] = parts.map((part, index) =>
    index % 2 === 0 ? (
      withCitations(part, cited, `t${index}`)
    ) : (
      <strong key={`b${index}`}>{withCitations(part, cited, `b${index}`)}</strong>
    ),
  );
  // dir="auto": Arabic answers read right to left.
  return (
    <p className="answer__text" dir="auto">
      {content}
    </p>
  );
}

function pagesLabel(pages: number[]): string | null {
  if (pages.length === 0) return null;
  return pages.length === 1 ? `Page ${pages[0]}` : `Pages ${pages.join(", ")}`;
}

function SearchHitItem({ hit, cited }: { hit: SearchHit; cited: boolean }) {
  const pages = pagesLabel(hit.page_numbers);
  return (
    <li id={searchHitId(hit.rank)} className={`search-hit${cited ? " search-hit--cited" : ""}`}>
      <div className="search-hit__header">
        <span className="search-hit__rank">[{hit.rank}]</span>
        <span className="search-hit__file">{hit.dce_file_path}</span>
        {pages && <span className="search-hit__pages">{pages}</span>}
        {cited && <span className="tag tag--accent">Cited</span>}
      </div>
      {hit.headings.length > 0 && (
        <p className="search-hit__headings" dir="auto">
          {hit.headings.join(" › ")}
        </p>
      )}
      <p className="search-hit__text" dir="auto">
        {hit.text}
      </p>
    </li>
  );
}

// Asks a query about one tender and shows the answer above the search hits
// it was generated from. Only shown for tenders whose DCE files have chunks.
export function TenderQuery({ tender }: { tender: TenderKey }) {
  const [query, setQuery] = useState("");
  const [state, setState] = useState<State>({ kind: "idle" });
  const controller = useRef<AbortController | null>(null);

  // Drop a pending request when leaving the page.
  useEffect(() => () => controller.current?.abort(), []);

  const trimmed = query.trim();

  // From the form, or Enter in the text area.
  function submit(event: { preventDefault: () => void }) {
    event.preventDefault();
    if (!trimmed || state.kind === "asking") return;
    controller.current?.abort();
    const current = new AbortController();
    controller.current = current;
    setState({ kind: "asking" });
    askTender(tender, trimmed, current.signal)
      .then((answer) => setState({ kind: "answered", answer }))
      .catch((error: unknown) => {
        if (current.signal.aborted) return;
        console.error(error);
        setState({ kind: "error", message: errorMessage(error) });
      });
  }

  return (
    <div className="card tender-query">
      <form className="tender-query__form" onSubmit={submit}>
        <label htmlFor="tender-query-input" className="tender-query__label">
          Ask about this tender's DCE files, in French or Arabic
        </label>
        <textarea
          id="tender-query-input"
          className="tender-query__input"
          dir="auto"
          rows={3}
          maxLength={MAX_QUERY_LENGTH}
          value={query}
          placeholder="Quel est le montant du cautionnement provisoire ?"
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            // Enter asks; Shift+Enter starts a new line.
            if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
              submit(event);
            }
          }}
        />
        <div className="tender-query__footer">
          <span className="tender-query__count">
            {query.length}/{MAX_QUERY_LENGTH}
          </span>
          <button
            type="submit"
            className="button button--primary"
            disabled={!trimmed || state.kind === "asking"}
          >
            Ask
          </button>
        </div>
      </form>
      <div aria-live="polite">
        {state.kind === "asking" && (
          <p className="message tender-query__waiting">
            <span className="spinner" aria-hidden="true" /> Searching the DCE files…
          </p>
        )}
        {state.kind === "error" && <p className="message message--error">{state.message}</p>}
        {state.kind === "answered" && <AnswerView answer={state.answer} />}
      </div>
    </div>
  );
}

function AnswerView({ answer }: { answer: TenderAnswer }) {
  const cited = new Set(answer.cited);
  return (
    <div className="answer">
      <AnswerText text={answer.answer} cited={cited} />
      {answer.search_hits.length > 0 && (
        <>
          <h4 className="subsection__title">Search hits</h4>
          <ol className="search-hits">
            {answer.search_hits.map((hit) => (
              <SearchHitItem key={hit.rank} hit={hit} cited={cited.has(hit.rank)} />
            ))}
          </ol>
        </>
      )}
    </div>
  );
}
