import type { Lead } from "@/types";
import { parseBudgetRange } from "@/lib/score";

/**
 * Questions asked by Ava, and what each answer changes on the lead.
 *
 * Browser-only demo mode uses these rules. With the API, FastAPI owns them
 * (backend/app/services/qualification_flow.py) and the chat shows what it returns.
 * `step` is always the index of the question being answered.
 */
export interface QualificationQuestion {
  message: string;
  quickReplies: string[];
}

export const QUESTIONS: QualificationQuestion[] = [
  {
    message: "What brings you here today?",
    quickReplies: ["I need AI automation", "I need a CRM integration", "I want to book a meeting", "I have a question"],
  },
  {
    message: "Great choice! What specific business process would you like to automate or improve?",
    quickReplies: ["Lead qualification", "Follow-up emails", "Calendar booking", "Data entry"],
  },
  {
    message: "Which tools are you currently using in your business?",
    quickReplies: ["HubSpot", "Salesforce", "Google Workspace", "None / Manual"],
  },
  {
    message: "What is your estimated budget for this project?",
    quickReplies: ["Less than $1,000", "$1,000 – $3,000", "$3,000 – $5,000", "$5,000 – $10,000", "More than $10,000"],
  },
  {
    message: "When would you like to get started?",
    quickReplies: ["Immediately", "Within 30 days", "Within 3 months", "More than 3 months"],
  },
  {
    message: "Are you the final decision-maker for this project?",
    quickReplies: ["Yes, I decide", "No, I need approval", "It's a team decision"],
  },
];

export const BOOK_REPLY = "Yes, book a meeting!";
export const INFO_REPLY = "Send me more info";
export const LATER_REPLY = "Not right now";
export const CLOSING_REPLIES = [BOOK_REPLY, INFO_REPLY, LATER_REPLY];

const HOT_MESSAGE = "Your project is a strong fit: you can book a call at any time.";

/** "Book a meeting", "schedule a call"… but not "Calendar booking", which is an answer. */
export function isBookingRequest(text: string): boolean {
  return /\b(book|schedule|arrange|réserver|planifier)\b.*\b(meeting|call|demo|appointment|appel|rendez-vous|rdv)\b/i.test(
    text
  );
}

export function openingMessage(lead: Pick<Lead, "firstName" | "companyName">): string {
  return `Hi ${lead.firstName}! I'm Ava, your AI Sales Assistant.\nI'll help qualify your project for ${lead.companyName}. ${QUESTIONS[0].message}`;
}

export function closingMessage(score: number, temperature: Lead["temperature"]): string {
  const head = `Based on our conversation, I've calculated your lead profile:\n\nLead Score: ${score}/100 — ${temperature} Lead\n\n`;
  if (temperature === "HOT") return `${head}You're a strong fit. Would you like to book a discovery call?`;
  if (temperature === "WARM") {
    return `${head}Our team has everything it needs to prepare a proposal. Would you like to book a discovery call?`;
  }
  return `${head}Your project is still taking shape, and we can help you define it. Would you like a short call, or some reading first?`;
}

/** Question in progress, found from the last message Ava sent. */
export function stepFromMessage(content: string | undefined): number {
  if (!content) return 0;
  const index = QUESTIONS.findIndex((question) => content.endsWith(question.message));
  return index === -1 ? QUESTIONS.length : index;
}

export function quickRepliesFor(step: number, temperature: Lead["temperature"]): string[] {
  const question = QUESTIONS[step];
  if (!question) return CLOSING_REPLIES;
  return temperature === "HOT" ? [...question.quickReplies, BOOK_REPLY] : question.quickReplies;
}

export function isHandoffRequest(text: string): boolean {
  return /\b(human|real person|salesperson|sales rep|someone|humain|conseiller)\b/i.test(text)
    && /\b(speak|talk|chat|call|contact|parler|want|need)\b/i.test(text);
}

export function nextMessage(
  step: number,
  score: number,
  temperature: Lead["temperature"],
  becameHot: boolean
): string {
  const question = QUESTIONS[step];
  if (!question) return closingMessage(score, temperature);
  return becameHot ? `${HOT_MESSAGE}\n\n${question.message}` : question.message;
}

function needWithDetail(current: string | undefined, label: string, value: string): string {
  const lines = (current ?? "").split("\n").filter((line) => line.trim() && !line.startsWith(`${label}: `));
  return [...lines, `${label}: ${value}`].join("\n");
}

/** Fields changed by one answer. An unclear answer changes nothing: no value is guessed. */
export function patchFromAnswer(lead: Lead, step: number, rawAnswer: string): Partial<Lead> {
  const answer = rawAnswer.trim();
  const lower = answer.toLowerCase();
  const serviceKnown = !["", "other"].includes((lead.serviceInterest ?? "").trim().toLowerCase());
  const service = (value: string | undefined): Partial<Lead> =>
    value && !serviceKnown ? { serviceInterest: value } : {};

  switch (step) {
    case 0:
      if (lower.includes("crm")) return service("CRM Automation");
      return /\b(ai|ia)\b|automat/.test(lower) ? service("AI Automation") : {};
    case 1: {
      const process = lower.includes("lead")
        ? "AI Automation"
        : lower.includes("follow")
          ? "CRM Automation"
          : lower.includes("calendar") || lower.includes("booking")
            ? "n8n Workflow Development"
            : lower.includes("data")
              ? "Custom Software Development"
              : undefined;
      return {
        ...service(process),
        needDescription: needWithDetail(lead.needDescription, "Process to improve", answer),
      };
    }
    case 2:
      return { needDescription: needWithDetail(lead.needDescription, "Current tools", answer) };
    case 3:
      return parseBudgetRange(answer);
    case 4:
      return answer ? { timeline: answer } : {};
    case 5:
      return answer ? { decisionAuthority: answer } : {};
    default:
      return {};
  }
}
