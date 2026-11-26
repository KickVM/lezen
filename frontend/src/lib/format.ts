/** Opmaak van datums en tijden voor Lezen (Nederlands, Europe/Amsterdam). */

const dateFormat = new Intl.DateTimeFormat("nl-NL", {
  timeZone: "Europe/Amsterdam",
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "2-digit",
  minute: "2-digit",
});

/** "23 nov 2026, 09:00"; leeg bij een ongeldige datum. */
export function itemDate(iso: string | null | undefined): string {
  if (!iso) return "";
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  return dateFormat.format(at);
}
