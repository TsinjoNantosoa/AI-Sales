import type { Appointment } from "@/types";

/** "EST", "GMT+1"…: short name of a time zone on a given day. */
export function timeZoneName(timeZone: string, date: Date = new Date()): string {
  try {
    const parts = new Intl.DateTimeFormat("en-US", { timeZone, timeZoneName: "short" }).formatToParts(date);
    return parts.find((part) => part.type === "timeZoneName")?.value ?? timeZone;
  } catch {
    return timeZone;
  }
}

export function getGoogleCalendarUrl(appt: {
  title: string;
  date: string;
  time: string;
  duration: number;
  /** Time zone of `date` and `time`: the visitor may live in another one. */
  timezone?: string;
  details?: string;
  location?: string;
}): string {
  const start = new Date(`${appt.date}T${appt.time}:00Z`);
  const end = new Date(start.getTime() + appt.duration * 60_000);
  // Without "Z", Google Calendar reads the hours in the time zone given by "ctz"
  const fmt = (d: Date) => d.toISOString().slice(0, 19).replace(/[-:]/g, "");
  const url = new URL("https://calendar.google.com/calendar/render");
  url.searchParams.set("action", "TEMPLATE");
  url.searchParams.set("text", appt.title);
  url.searchParams.set("dates", `${fmt(start)}/${fmt(end)}`);
  if (appt.timezone) url.searchParams.set("ctz", appt.timezone);
  if (appt.details) url.searchParams.set("details", appt.details);
  if (appt.location) url.searchParams.set("location", appt.location);
  return url.toString();
}

/** Confirmed meetings still to come, the closest first. Hours are those of each meeting's zone. */
export function nextMeetings(appointments: Appointment[], limit: number, now = new Date()): Appointment[] {
  const localNow = (timeZone: string) =>
    now.toLocaleString("sv-SE", { timeZone, dateStyle: "short", timeStyle: "short" });
  const start = (a: Appointment) => `${a.date} ${a.time}`;
  return appointments
    .filter((a) => a.status === "Confirmed" && start(a) >= localNow(a.timezone))
    .sort((a, b) => start(a).localeCompare(start(b)))
    .slice(0, limit);
}
