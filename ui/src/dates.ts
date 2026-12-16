// Checks and formats the API's dates. The API sends a deadline as ISO 8601
// already in Moroccan local time (e.g. "2026-11-04T10:00:00+01:00") and a
// publication date as an ISO date ("2026-10-03"). Both are formatted straight
// from the string, never through Date, so the browser's timezone can't shift them.

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/;
const ISO_TIME = /T(\d{2}):(\d{2})/;

// Whether a string is a full ISO date naming a real day, e.g. "2026-10-03".
// Years before 1000 are a year still being typed.
export function isIsoDate(value: string): boolean {
  if (!/^[1-9]\d{3}-\d{2}-\d{2}$/.test(value)) return false;
  // Date rolls an impossible day over to the next month, or is invalid.
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().startsWith(value);
}

// "2026-10-03" (or the date part of a datetime) as "03/10/2026", the
// platform's own format.
export function formatDate(iso: string): string {
  const match = ISO_DATE.exec(iso);
  if (!match) return iso;
  const [, year, month, day] = match;
  return `${day}/${month}/${year}`;
}

// The deadline's date and its time of day (HH:mm), as Morocco shows them.
export function splitDeadline(iso: string): { date: string; time: string | null } {
  const time = ISO_TIME.exec(iso);
  return { date: formatDate(iso), time: time ? `${time[1]}:${time[2]}` : null };
}
