# 04: Landing page

**What to build:** A first-time visitor opening `/` sees an English landing page for TenderPy, laid out after datao.ma's structure and feel but with none of its copy, imagery or branding. Sections, top to bottom: a hero (headline, subtitle, "Try for free" button, "Free. No account needed."), live stats, three feature sections (search and filter tenders; download DCE archives; ask questions about a tender's DCE files), an Insights section, a FAQ, and a final "Try for free" call to action. Every "Try for free" goes straight to `/tenders`, with no sign-up or login. The landing page has no sidebar; inside the app, the sidebar's TenderPy logo links back to `/`. The hero has room for the screenshot added in ticket 05. See `.scratch/landing-and-filters/spec.md`.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [x] `/` renders the landing page outside the app layout (no sidebar); `/tenders`, `/tenders/:id` and `/insights` are unchanged and still reachable directly
- [x] Every "Try for free" is a plain link to `/tenders`; the page offers no sign-up, login, subscription or pricing
- [x] Live stats from existing endpoints: **tenders tracked** (coverage, all time), **open now** (coverage, all time, open only), **new this week** (new-this-week list length), **closing within 14 days** (sum of the closing-soon buckets); each shows a dash while loading or on error, and the rest of the page still renders
- [x] Three feature sections and an Insights section, using the domain vocabulary in `CONTEXT.md`
- [x] FAQ built from native disclosure elements, covering what TenderPy is, what it costs, where the data comes from, how fresh it is, and whether an account is needed
- [x] No client logos, testimonials, pricing or blog
- [x] Styling reuses the app's tokens and Inter font; the page reads well at desktop and phone width
- [x] The sidebar's TenderPy brand links to `/`
- [ ] Operator's browser check recorded in Comments: every section, both widths, "Try for free" lands on `/tenders`, sidebar brand returns to `/`

## Comments

**2026-12-15, agent:** Code done; the operator's browser check is still open, so the status stays `ready-for-agent` until it is recorded. The page is `ui/src/pages/LandingPage.tsx`. `useLoad` moved out of `InsightsPage` so the stats share it, and the logo is now a shared `Brand` link.

Checked with headless Chrome against a local API, at 1280px and 390px: every section renders, no horizontal overflow, both "Try for free" buttons point to `/tenders`, clicking the last one lands there at the top of the page, and the sidebar brand returns to `/`. `/tenders`, `/tenders/1` and `/insights` open directly. With the coverage endpoint blocked only its two stats show a dash; with every insights endpoint blocked all four do, and the page still renders. Type-check, build and the 208 unit tests pass.

Decisions beyond the ticket:

- **Release order:** the first feature's copy describes filtering by category, location and publication date, which tickets 01-03 add. Don't deploy this page before them, or cut that sentence and its sketch first.
- A slim header with the logo and a "Browse tenders" link sits above the hero, and the Insights section links to `/insights`.
- `ScrollToTop` opens a page followed from a link at its top, app-wide. Without it "Try for free" at the bottom of the page would open the tenders table part-way down.
- No empty frame is shown for the screenshot; a comment in `Hero` marks where ticket 05 puts it.
