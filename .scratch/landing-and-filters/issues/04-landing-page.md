# 04: Landing page

**What to build:** A first-time visitor opening `/` sees an English landing page for TenderPy, laid out after datao.ma's structure and feel but with none of its copy, imagery or branding. Sections, top to bottom: a hero (headline, subtitle, "Try for free" button, "Free. No account needed."), live stats, three feature sections (search and filter tenders; download DCE archives; ask questions about a tender's DCE files), an Insights section, a FAQ, and a final "Try for free" call to action. Every "Try for free" goes straight to `/tenders`, with no sign-up or login. The landing page has no sidebar; inside the app, the sidebar's TenderPy logo links back to `/`. The hero has room for the screenshot added in ticket 05. See `.scratch/landing-and-filters/spec.md`.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `/` renders the landing page outside the app layout (no sidebar); `/tenders`, `/tenders/:id` and `/insights` are unchanged and still reachable directly
- [ ] Every "Try for free" is a plain link to `/tenders`; the page offers no sign-up, login, subscription or pricing
- [ ] Live stats from existing endpoints: **tenders tracked** (coverage, all time), **open now** (coverage, all time, open only), **new this week** (new-this-week list length), **closing within 14 days** (sum of the closing-soon buckets); each shows a dash while loading or on error, and the rest of the page still renders
- [ ] Three feature sections and an Insights section, using the domain vocabulary in `CONTEXT.md`
- [ ] FAQ built from native disclosure elements, covering what TenderPy is, what it costs, where the data comes from, how fresh it is, and whether an account is needed
- [ ] No client logos, testimonials, pricing or blog
- [ ] Styling reuses the app's tokens and Inter font; the page reads well at desktop and phone width
- [ ] The sidebar's TenderPy brand links to `/`
- [ ] Operator's browser check recorded in Comments: every section, both widths, "Try for free" lands on `/tenders`, sidebar brand returns to `/`
