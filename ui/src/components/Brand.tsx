import { Link } from "react-router";

// The TenderPy logo and name, linking to the landing page.
export function Brand() {
  return (
    <Link to="/" className="brand">
      <span className="brand__logo">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
          <path d="M5 6h14M12 6v13" />
        </svg>
      </span>
      <span className="brand__name">TenderPy</span>
    </Link>
  );
}
