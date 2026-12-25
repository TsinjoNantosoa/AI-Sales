import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { getGoogleCalendarUrl, timeZoneName } from "@/lib/calendar";
import { cumulativeFunnel } from "@/lib/funnel";
import { QUESTIONS, isBookingRequest, patchFromAnswer } from "@/lib/qualificationFlow";
import { computeLeadScore, parseBudgetRange } from "@/lib/score";
import { BookMeetingPage } from "@/pages/public/BookMeetingPage";
import { createAppointment, createLead, getDatabase, resetDatabase } from "@/mocks/mockRepository";
import { appointmentService } from "@/services/appointmentService";
import { chatService } from "@/services/chatService";
import type { Lead, PipelineMetric } from "@/types";

const ANSWERS = ["I need AI automation", "Lead qualification", "HubSpot", "More than $10,000", "Immediately", "Yes, I decide"];

function newLead(data: Partial<Lead> = {}): Lead {
  return createLead({
    firstName: "Nadia",
    lastName: "Berg",
    companyName: "Lumen Studio",
    email: "nadia@lumen.example",
    country: "France",
    language: "en",
    serviceInterest: "",
    needDescription: "",
    source: "Website",
    score: 0,
    temperature: "COLD",
    status: "NEW",
    priority: "Medium",
    consentGiven: true,
    tags: [],
    ...data,
  } as Omit<Lead, "id" | "createdAt" | "updatedAt">);
}

describe("qualification answers", () => {
  it("stores each answer in its own field", () => {
    let lead = newLead();
    const changed = ANSWERS.map((answer, step) => {
      const patch = patchFromAnswer(lead, step, answer);
      lead = { ...lead, ...patch };
      return Object.keys(patch).sort();
    });
    expect(changed).toEqual([
      ["serviceInterest"],
      ["needDescription"],
      ["needDescription"],
      ["budgetMax", "budgetMin", "estimatedValue"],
      ["timeline"],
      ["decisionAuthority"],
    ]);
    expect(lead.needDescription).toBe("Process to improve: Lead qualification\nCurrent tools: HubSpot");
  });

  it("reads every suggested budget as its own range", () => {
    expect(QUESTIONS[3].quickReplies.map((reply) => parseBudgetRange(reply).budgetMax)).toEqual([
      1000, 3000, 5000, 10000, 25000,
    ]);
    expect(parseBudgetRange("It depends")).toEqual({});
    expect(parseBudgetRange("We are 5 people")).toEqual({});
  });

  it("never scores a later start higher", () => {
    const scores = QUESTIONS[4].quickReplies.map((timeline) => computeLeadScore({ timeline }).total);
    expect(scores).toEqual([...scores].sort((a, b) => b - a));
    expect(scores[2]).toBeGreaterThan(scores[3]);
  });

  it("tells a booking request from an answer", () => {
    expect(isBookingRequest("Yes, book a meeting!")).toBe(true);
    expect(isBookingRequest("I want to book a meeting")).toBe(true);
    expect(isBookingRequest("Calendar booking")).toBe(false);
  });
});

describe("visitor chat (demo mode)", () => {
  beforeEach(() => resetDatabase());

  it("asks the six questions, alerts once and keeps the conversation after a reload", async () => {
    const lead = newLead();
    let session = await chatService.open(lead.id);
    for (const [step, answer] of ANSWERS.entries()) {
      expect(session.step).toBe(step);
      const turn = await chatService.answer(session, answer);
      session = { ...session, ...turn };
    }
    expect(session.step).toBe(QUESTIONS.length);
    expect(session.lead.temperature).toBe("HOT");
    expect(session.lead.timeline).toBe("Immediately");
    expect(session.quickReplies[0]).toBe("Yes, book a meeting!");

    const alerts = getDatabase().notifications.filter(
      (n) => n.title === "Hot lead detected" && n.relatedId === lead.id
    );
    expect(alerts).toHaveLength(1);

    const reopened = await chatService.open(lead.id);
    expect(reopened.step).toBe(QUESTIONS.length);
    expect(reopened.messages.filter((m) => m.sender === "user").map((m) => m.content)).toEqual(ANSWERS);
  }, 20_000);

  it("hands over to a person on request", async () => {
    const lead = newLead();
    const session = await chatService.open(lead.id);
    const turn = await chatService.answer(session, "Can I speak to a human please?");
    expect(turn.reply).toMatch(/specialist/i);
    expect(turn.quickReplies).toEqual([]);
    expect(getDatabase().conversations.find((c) => c.id === session.conversationId)?.humanHandoffRequested).toBe(true);
  });
});

describe("booking", () => {
  beforeEach(() => resetDatabase());

  it("offers only slots where the whole meeting fits", async () => {
    const lead = newLead();
    createAppointment({
      leadId: lead.id,
      leadName: "Nadia Berg",
      leadCompany: "Lumen Studio",
      leadEmail: lead.email,
      assignedUserId: "u2",
      salespersonName: "Sarah Johnson",
      date: "2031-03-03",
      time: "10:00",
      duration: 30,
      timezone: "America/New_York",
      type: "30-minute discovery call",
      status: "Confirmed",
      googleMeet: true,
    });
    const short = await appointmentService.getAvailableSlots("2031-03-03", "u2", 30);
    const long = await appointmentService.getAvailableSlots("2031-03-03", "u2", 60);
    expect(short).toContain("09:30");
    expect(short).not.toContain("10:00");
    expect(long).not.toContain("09:30");
    expect(long).toContain("10:30");
  });

  it("puts each date under its own weekday", async () => {
    vi.useFakeTimers({ now: new Date("2027-01-06T10:00:00"), toFake: ["Date"] }); // a Wednesday
    try {
      render(
        <MemoryRouter initialEntries={["/book"]}>
          <BookMeetingPage />
        </MemoryRouter>
      );
      fireEvent.click(screen.getByRole("button", { name: /30-minute Discovery Call/i }));
      const days = screen.getAllByRole("button", { name: /day, January \d+, 2027/ });
      expect(days[0]).toHaveAccessibleName("Monday, January 4, 2027");
      expect(days[0]).toBeDisabled();
      expect(screen.getByRole("button", { name: "Wednesday, January 6, 2027" })).toBeDisabled();
      expect(screen.getByRole("button", { name: "Thursday, January 7, 2027" })).toBeEnabled();
      expect(screen.getByRole("button", { name: "Saturday, January 9, 2027" })).toBeDisabled();
      await waitFor(() => expect(screen.getByText("Sarah Johnson")).toBeInTheDocument());
    } finally {
      vi.useRealTimers();
    }
  });

  it("keeps the hour of the meeting's own time zone in Google Calendar", () => {
    const url = new URL(
      getGoogleCalendarUrl({ title: "Call", date: "2027-01-06", time: "10:00", duration: 30, timezone: "America/New_York" })
    );
    expect(url.searchParams.get("dates")).toBe("20270106T100000/20270106T103000");
    expect(url.searchParams.get("ctz")).toBe("America/New_York");
    expect(timeZoneName("America/New_York", new Date("2027-01-06"))).toBe("EST");
    expect(timeZoneName("America/New_York", new Date("2027-07-06"))).toBe("EDT");
  });
});

describe("conversion funnel", () => {
  it("never goes above 100% and leaves lost leads out", () => {
    const stage = (status: PipelineMetric["status"], count: number): PipelineMetric => ({
      status,
      label: status,
      count,
      value: 0,
    });
    const funnel = cumulativeFunnel([stage("NEW", 4), stage("QUALIFIED", 9), stage("WON", 2), stage("LOST", 5)]);
    expect(funnel.map((s) => s.count)).toEqual([15, 11, 2]);
  });
});
