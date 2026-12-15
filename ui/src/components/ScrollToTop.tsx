import { useLayoutEffect } from "react";
import { NavigationType, useLocation, useNavigationType } from "react-router";

// Starts a newly opened page at its top: following a link keeps the scroll
// position otherwise. Back and forward are left to the browser.
export function ScrollToTop() {
  const { pathname } = useLocation();
  const navigationType = useNavigationType();

  useLayoutEffect(() => {
    if (navigationType === NavigationType.Push) window.scrollTo(0, 0);
    // Only a new page scrolls, not a filter or page change in its URL.
  }, [pathname]);

  return null;
}
