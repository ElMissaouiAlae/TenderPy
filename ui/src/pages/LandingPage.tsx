import type { ReactNode } from "react";
import { Link } from "react-router";

import { getClosingSoon, getCoverage, getNewThisWeek } from "../api/client";
import tendersPage from "../assets/tenders-page.webp";
import { Brand } from "../components/Brand";
import { orDash } from "../components/orDash";
import { useLoad, type Load } from "../useLoad";

// What a first-time visitor sees at `/`. It sits outside the app layout, so
// it has no sidebar; "Try for free" leads straight to the tenders page.
export function LandingPage() {
  return (
    <div className="landing">
      <header className="landing__header">
        <div className="landing__inner">
          <Brand />
          <Link to="/tenders">Browse tenders</Link>
        </div>
      </header>
      <main>
        <Hero />
        <Stats />
        <div className="landing__inner landing-features">
          <Feature
            title="Find the tenders in your trade and area"
            sketch={<FilterSketch />}
          >
            Filter Moroccan public tenders by category, location and publication date, or list only
            those closing soon. Each tender shows its public buyer, reference and deadline.
          </Feature>
          <Feature title="Download the DCE archive in one click" sketch={<ArchiveSketch />}>
            The consultation documents of a tender come as a single zip file. When a tender has a
            DCE archive, download it from the list or from the tender's own page.
          </Feature>
          <Feature title="Ask a tender, get a cited answer" sketch={<AnswerSketch />}>
            Once a tender's DCE files are searchable, type a query about them in French or Arabic.
            The answer cites the passages it comes from, so you can check it yourself.
          </Feature>
          <Feature
            title="See the bigger picture with Insights"
            sketch={<InsightsSketch />}
            link={{ to: "/insights", label: "Open Insights" }}
          >
            See which tenders are closing soon, which are new this week, and which public buyers,
            categories and locations have the most tenders, across everything TenderPy tracks.
          </Feature>
        </div>
        <Faq />
        <section className="landing__inner landing-cta">
          <h2 className="landing__title">Find your next tender</h2>
          <TryForFree />
        </section>
      </main>
    </div>
  );
}

function TryForFree() {
  return (
    <>
      <Link to="/tenders" className="button button--primary">
        Try for free
      </Link>
      <p className="landing__note">Free. No account needed.</p>
    </>
  );
}

function Hero() {
  return (
    <section className="landing-hero">
      <div className="landing__inner">
        <div className="landing-hero__content">
          <h1 className="landing__title landing-hero__title">
            Moroccan public tenders, without the digging
          </h1>
          <p className="landing__text">
            TenderPy gathers public tenders and their consultation documents in one place, so you
            can decide faster which ones are worth a bid.
          </p>
          <TryForFree />
        </div>
        {/* A 1280x800 capture of /tenders at 2x. Its size reserves the space
            before it loads, so the page below doesn't jump. */}
        <img
          className="landing-hero__screenshot"
          src={tendersPage}
          width={2560}
          height={1600}
          alt="The TenderPy tenders page: filters for publication date, category, location and closing soon, above a table of public tenders with their reference, public buyer, deadline and a download button."
        />
      </div>
    </section>
  );
}

// Live figures. Each loads on its own, so one failing leaves the others.
function Stats() {
  const tracked = useLoad((signal) => getCoverage({ period: "all", openOnly: false }, signal), []);
  const open = useLoad((signal) => getCoverage({ period: "all", openOnly: true }, signal), []);
  const newThisWeek = useLoad((signal) => getNewThisWeek({ openOnly: false }, signal), []);
  const closingSoon = useLoad(getClosingSoon, []);

  return (
    <section className="landing-stats" aria-label="TenderPy in numbers">
      <dl className="landing__inner landing-stats__list">
        <Stat label="Tenders tracked" value={figure(tracked, (data) => data.tender_count)} />
        <Stat label="Open now" value={figure(open, (data) => data.tender_count)} />
        <Stat label="New this week" value={figure(newThisWeek, (data) => data.length)} />
        <Stat
          label="Closing within 14 days"
          value={figure(
            closingSoon,
            (data) => data.lt3.length + data["3to7"].length + data["7to14"].length,
          )}
        />
      </dl>
    </section>
  );
}

// The figure as text, or null while it is loading or when it failed to load.
function figure<T>(state: Load<T>, read: (data: T) => number): string | null {
  return state.kind === "loaded" ? read(state.data).toLocaleString("en") : null;
}

function Stat({ label, value }: { label: string; value: string | null }) {
  return (
    <div className="landing-stats__item">
      <dt>{label}</dt>
      <dd>{orDash(value)}</dd>
    </div>
  );
}

function Feature({
  title,
  sketch,
  link,
  children,
}: {
  title: string;
  sketch: ReactNode;
  link?: { to: string; label: string };
  children: ReactNode;
}) {
  return (
    <section className="landing-feature">
      <div className="landing-feature__text">
        <h2 className="landing__title">{title}</h2>
        <p className="landing__text">{children}</p>
        {link && (
          <Link to={link.to} className="landing-feature__link">
            {link.label}
          </Link>
        )}
      </div>
      {/* Decorative: the text says everything the sketch shows. */}
      <div className="card landing-sketch" aria-hidden="true">
        {sketch}
      </div>
    </section>
  );
}

// The sketches show the kind of content each feature has, not real tenders.

function FilterSketch() {
  return (
    <>
      <div className="landing-sketch__row">
        <span className="landing-sketch__muted">Category</span>
        <span className="tags">
          <span className="tag tag--accent">Travaux</span>
          <span className="tag tag--accent">Services</span>
        </span>
      </div>
      <div className="landing-sketch__row">
        <span className="landing-sketch__muted">Location</span>
        <span className="tags">
          <span className="tag tag--accent">Fès</span>
          <span className="tag tag--accent">Meknès</span>
        </span>
      </div>
      <div className="landing-sketch__row">
        <span className="landing-sketch__muted">Deadline</span>
        <span className="days-left days-left--soon">Closing soon</span>
      </div>
    </>
  );
}

function ArchiveSketch() {
  return (
    <>
      <div className="landing-sketch__row">
        <strong>DCE archive</strong>
        <span className="tag tag--accent">.zip</span>
      </div>
      <div className="landing-sketch__row">Règlement de consultation</div>
      <div className="landing-sketch__row">Cahier des prescriptions spéciales</div>
      <div className="landing-sketch__row">Bordereau des prix</div>
    </>
  );
}

function AnswerSketch() {
  return (
    <>
      <p className="landing-sketch__query" lang="fr">
        Quel est le délai d'exécution ?
      </p>
      <p className="landing-sketch__answer" lang="fr">
        Le délai d'exécution est de six mois. <strong>[1]</strong>
      </p>
      <p className="landing-sketch__muted">[1] Règlement de consultation, page 4</p>
    </>
  );
}

const SKETCH_BARS = [
  { label: "Travaux", width: "100%" },
  { label: "Services", width: "65%" },
  { label: "Fournitures", width: "40%" },
];

function InsightsSketch() {
  return (
    <>
      <strong>Top categories</strong>
      <div className="bar-list">
        {SKETCH_BARS.map(({ label, width }) => (
          <div key={label} className="bar-list__item">
            <span className="bar-list__label">{label}</span>
            <span className="bar-list__track">
              <span className="bar-list__bar" style={{ width }} />
            </span>
          </div>
        ))}
      </div>
    </>
  );
}

const FAQ: { question: string; answer: ReactNode }[] = [
  {
    question: "What is TenderPy?",
    answer:
      "A dashboard for businesses that bid on Moroccan public tenders. It lists tenders, offers " +
      "their DCE archives (the consultation documents) for download, and answers queries about a " +
      "tender from its DCE files once they are searchable.",
  },
  {
    question: "What does it cost?",
    answer: "Nothing. TenderPy is free, with no paid tier and no payment details to enter.",
  },
  {
    question: "Where does the data come from?",
    answer:
      "From marchespublics.gov.ma, Morocco's public procurement portal. TenderPy is not the " +
      "portal: check a tender there before you bid, and submit your bid there.",
  },
  {
    question: "How fresh is it?",
    answer: (
      <>
        It is as fresh as the last update, which picks up tenders published in the 3 days before
        it. Updates can be paused, so check <Link to="/insights">Insights</Link>: with the period
        set to all time, it shows the latest publication date in the data.
      </>
    ),
  },
  {
    question: "Do I need an account?",
    answer:
      "No. There is no sign-up and no login: open the tenders page and start. Queries about " +
      "tenders share a daily limit.",
  },
];

function Faq() {
  return (
    <section className="landing-faq" aria-labelledby="faq-title">
      <div className="landing__inner">
        <div className="landing-faq__content">
          <h2 id="faq-title" className="landing__title">
            Frequently asked questions
          </h2>
          {FAQ.map(({ question, answer }) => (
            <details key={question} className="landing-faq__item">
              <summary>{question}</summary>
              <p>{answer}</p>
            </details>
          ))}
        </div>
      </div>
    </section>
  );
}
