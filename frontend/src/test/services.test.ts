import { describe, it, expect, beforeEach } from "vitest";
import { authService } from "@/services/authService";
import { leadService } from "@/services/leadService";
import { appointmentService } from "@/services/appointmentService";
import {
  resetDatabase,
  getDatabase,
  moveLead,
  createLead,
} from "@/mocks/mockRepository";
import { computeLeadScore, temperatureFromScore } from "@/lib/score";
import { STORAGE_KEYS } from "@/lib/constants";
import type { Lead, LeadScoreBreakdown } from "@/types";

describe("authService", () => {
  it("logs in with valid admin credentials", async () => {
    const result = await authService.login("admin@aisales.demo", "Demo123!");
    expect(result.user.email).toBe("admin@aisales.demo");
    expect(result.user.role).toBe("ADMIN");
    expect(result.token).toBeTruthy();
  });

  it("rejects invalid credentials", async () => {
    await expect(authService.login("admin@aisales.demo", "wrong")).rejects.toThrow(
      "Invalid credentials"
    );
  });
});

describe("leadService", () => {
  beforeEach(() => {
    resetDatabase();
  });

  it("creates a lead that appears in the repository", async () => {
    const before = getDatabase().leads.length;
    const lead = await leadService.createLead({
      firstName: "Test",
      lastName: "Lead",
      companyName: "Acme",
      email: "test@acme.com",
      country: "France",
      serviceInterest: "AI Automation",
      needDescription: "Need automation for sales qualification process",
      source: "Website",
      consentGiven: true,
    });
    expect(lead.id).toBeTruthy();
    expect(lead.status).toBe("NEW");
    expect(getDatabase().leads.length).toBe(before + 1);
    expect(getDatabase().leads[0].email).toBe("test@acme.com");
  });

  it("changes lead status via moveLead", () => {
    const lead = getDatabase().leads[0];
    const updated = moveLead(lead.id, "QUALIFIED");
    expect(updated.status).toBe("QUALIFIED");
    expect(getDatabase().leads.find((l) => l.id === lead.id)?.status).toBe("QUALIFIED");
  });
});

describe("score", () => {
  it("computes temperature from score", () => {
    expect(temperatureFromScore(20)).toBe("COLD");
    expect(temperatureFromScore(50)).toBe("WARM");
    expect(temperatureFromScore(80)).toBe("HOT");
    expect(temperatureFromScore(75, { hotThreshold: 80, warmThreshold: 50 })).toBe("WARM");
  });

  it("computes a coherent lead score", () => {
    const breakdown = computeLeadScore({
      firstName: "A",
      lastName: "B",
      email: "a@b.com",
      companyName: "Co",
      country: "US",
      serviceInterest: "AI Automation",
      needDescription: "We need a full AI sales qualification workflow for our team",
      budgetMax: 10000,
      timeline: "Immediately",
      decisionAuthority: "Yes, I decide",
      companySize: "51–200",
    });
    expect(breakdown.total).toBeGreaterThanOrEqual(70);
    expect(temperatureFromScore(breakdown.total)).toBe("HOT");
  });

  it("is the one shown for every demo lead", () => {
    resetDatabase();
    const { leads } = getDatabase();
    const calculated = leads.map((lead) => {
      const { total } = computeLeadScore(lead);
      return `${lead.id} ${total} ${temperatureFromScore(total)}`;
    });
    expect(leads.map((lead) => `${lead.id} ${lead.score} ${lead.temperature}`)).toEqual(calculated);
    expect(new Set(leads.map((lead) => lead.temperature))).toEqual(new Set(["HOT", "WARM", "COLD"]));
  });

  // Same table as backend/app/tests/test_scoring.py
  it.each<[Partial<Lead>, keyof LeadScoreBreakdown, number]>([
    [{}, "total", 0],
    [{ budgetMin: 0, budgetMax: 0 }, "budgetFit", 0],
    [{ budgetMin: 0, budgetMax: 1000 }, "budgetFit", 10],
    [{ budgetMin: 1000, budgetMax: 2000 }, "budgetFit", 12],
    [{ timeline: "Not defined yet" }, "urgency", 0],
    [{ timeline: "More than 3 months" }, "urgency", 8],
    [{ timeline: "Within 3 months" }, "urgency", 10],
    [{ serviceInterest: "" }, "serviceFit", 0],
    [{ serviceInterest: "Other" }, "serviceFit", 14],
    [{ decisionAuthority: "No, I need approval" }, "decisionAuthority", 8],
    [{ decisionAuthority: "With my partner" }, "decisionAuthority", 8],
    [{ decisionAuthority: "I don't know, my boss decides" }, "decisionAuthority", 8],
    [{ companySize: "1–10" }, "companySize", 8],
  ])("gives points only to an answer: %j", (lead, factor, points) => {
    expect(computeLeadScore(lead)[factor]).toBe(points);
  });

  it.each([
    "Not defined yet",
    "I don't know",
    "I don’t know yet.",
    "dont know",
    "I'm not sure yet",
    "Not decided",
    "No idea!",
    "Je ne sais pas encore",
    "Pas encore défini",
    "aucune idee",
  ])("does not take %j for an answer", (words) => {
    expect(computeLeadScore({ timeline: words, decisionAuthority: words })).toMatchObject({
      urgency: 0,
      decisionAuthority: 0,
    });
  });
});

describe("score of a lead managed in the CRM (demo mode)", () => {
  const contact = {
    firstName: "Nadia",
    lastName: "Berg",
    companyName: "Lumen Studio",
    email: "nadia@lumen.example",
    country: "",
    serviceInterest: "AI Automation",
    needDescription: "",
  };

  beforeEach(() => resetDatabase());

  it("follows the answers added by a salesperson", async () => {
    const lead = await leadService.createLead(contact);
    expect(lead).toMatchObject({ score: 28, temperature: "COLD" });

    expect(await leadService.updateLead(lead.id, { tags: ["Fair"], priority: "Low" })).toMatchObject({ score: 28 });
    const warm = await leadService.updateLead(lead.id, { budgetMin: 3000, budgetMax: 5000 });
    expect(warm).toMatchObject({ score: 48, temperature: "WARM" });
    const hot = await leadService.updateLead(lead.id, {
      timeline: "Within 30 days",
      decisionAuthority: "Yes, I decide",
    });
    expect(hot).toMatchObject({ score: 79, temperature: "HOT", priority: "High" });

    const { activities, notifications } = getDatabase();
    const updates = activities.filter((a) => a.leadId === lead.id && a.type === "scored");
    expect(updates.map((a) => a.description)).toEqual(["Score updated to 79 (HOT)", "Score updated to 48 (WARM)"]);
    expect(notifications.filter((n) => n.relatedId === lead.id).map((n) => n.title)).toEqual(["Hot lead detected"]);
  });

  it("keeps the company size given in the public form", async () => {
    const lead = await leadService.createLead({ ...contact, companySize: "51–200" });
    expect(lead).toMatchObject({ companySize: "51–200", score: 38 });
    expect(await leadService.scoreLead(lead.id)).toMatchObject({ score: 38 });
  });

  it("does not guess the temperature of an imported contact", async () => {
    const { imported } = await leadService.importLeads([contact]);
    expect(imported[0]).toMatchObject({ score: 29, temperature: "COLD" });
  });
});

describe("appointmentService", () => {
  beforeEach(() => {
    resetDatabase();
  });

  it("creates an appointment linked to a lead", async () => {
    const lead = getDatabase().leads[0];
    const appt = await appointmentService.createAppointment({
      leadId: lead.id,
      leadName: `${lead.firstName} ${lead.lastName}`,
      leadCompany: lead.companyName,
      leadEmail: lead.email,
      assignedUserId: "u2",
      salespersonName: "Sarah Johnson",
      date: "2030-01-15",
      time: "10:00",
      duration: 30,
      timezone: "America/New_York",
      type: "30-minute discovery call",
      status: "Confirmed",
      googleMeet: true,
      meetingLink: "https://meet.google.com/test",
    });
    expect(appt.id).toBeTruthy();
    expect(getDatabase().appointments[0].leadId).toBe(lead.id);
  });
});

describe("mockRepository persistence", () => {
  it("persists and reloads from localStorage", () => {
    resetDatabase();
    const before = getDatabase().leads.length;
    createLead({
      firstName: "Persist",
      lastName: "Test",
      companyName: "PersistCo",
      email: "persist@test.com",
      country: "US",
      language: "en",
      source: "Manual",
      serviceInterest: "Other",
      needDescription: "Persistence check for mock database",
      score: 45,
      temperature: "WARM",
      status: "NEW",
      consentGiven: true,
      tags: [],
      priority: "Medium",
    });
    const raw = localStorage.getItem(STORAGE_KEYS.mockDatabase);
    expect(raw).toBeTruthy();
    expect(JSON.parse(raw!).leads.length).toBe(before + 1);
  });
});
