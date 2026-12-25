import type { Lead, LeadScoreBreakdown, LeadTemperature } from "@/types";

type TemperatureThresholds = {
  hotThreshold?: number;
  warmThreshold?: number;
};

export function temperatureFromScore(
  score: number,
  thresholds: TemperatureThresholds = {},
): LeadTemperature {
  if (score >= (thresholds.hotThreshold ?? 70)) return "HOT";
  if (score >= (thresholds.warmThreshold ?? 40)) return "WARM";
  return "COLD";
}

/** "Not defined yet" in the public form, "I don't know" in the chat: this is not an answer. */
const NO_ANSWER =
  /^(not (defined|decided|sure)|i['’]?m not sure|(i )?(don['’]?t|do not) know|no idea|(je )?(ne )?sais pas|pas (encore )?(d[ée]fini|d[ée]cid[ée]|s[ûu]re?)|aucune id[ée]e)( yet| encore)?[ .!…]*$/;

function answerText(value?: string): string {
  const text = (value ?? "").trim().toLowerCase();
  return NO_ANSWER.test(text) ? "" : text;
}

/**
 * Same rules as backend/app/services/scoring.py.
 * A question without an answer gives no points: a lead gets warmer with what is known.
 */
export function computeLeadScore(lead: Partial<Lead> & {
  companySize?: string;
  decisionAuthority?: string;
}): LeadScoreBreakdown {
  let budgetFit = 0;
  if (lead.budgetMax && lead.budgetMax >= 10000) budgetFit = 25;
  else if (lead.budgetMax && lead.budgetMax >= 5000) budgetFit = 20;
  else if (lead.budgetMax && lead.budgetMax >= 3000) budgetFit = 15;
  else if (lead.budgetMin && lead.budgetMin >= 1000) budgetFit = 12;
  else if (lead.budgetMax || lead.budgetMin) budgetFit = 10;

  let urgency = 0;
  const timeline = answerText(lead.timeline);
  if (timeline.includes("immediately")) urgency = 20;
  else if (timeline.includes("30")) urgency = 16;
  else if (timeline.includes("3 month") && !timeline.includes("more than")) urgency = 10;
  else if (timeline) urgency = 8;

  let serviceFit = 0;
  const interest = answerText(lead.serviceInterest);
  // Whole words: "maintenance" or "email" must not count as "AI"
  if (interest.includes("automation") || /\b(ai|ia|rag)\b/.test(interest)) {
    serviceFit = 18;
  } else if (interest) {
    serviceFit = 14;
  }

  let decisionAuthority = 0;
  const auth = answerText(lead.decisionAuthority);
  if (auth.includes("team")) decisionAuthority = 10;
  else if (/\b(no|not|don['’]?t|cannot|can['’]?t|non|pas)\b/.test(auth)) decisionAuthority = 8;
  else if (/\byes\b|\boui\b|decide|décide|decision[- ]maker|décideur/.test(auth)) decisionAuthority = 15;
  else if (auth) decisionAuthority = 8;

  let companySize = 0;
  const size = answerText(lead.companySize);
  if (size.includes("500") || size.includes("201")) companySize = 12;
  else if (size.includes("51") || size.includes("11")) companySize = 10;
  else if (size) companySize = 8;

  let profileCompleteness = 0;
  if (lead.firstName) profileCompleteness += 2;
  if (lead.lastName) profileCompleteness += 2;
  if (lead.email) profileCompleteness += 2;
  if (lead.companyName) profileCompleteness += 2;
  if (lead.phone) profileCompleteness += 1;
  if (lead.needDescription && lead.needDescription.length > 20) profileCompleteness += 3;
  if (lead.country) profileCompleteness += 1;
  if (lead.serviceInterest) profileCompleteness += 2;
  profileCompleteness = Math.min(profileCompleteness, 15);

  const total = Math.min(
    100,
    budgetFit + urgency + serviceFit + decisionAuthority + companySize + profileCompleteness
  );

  return {
    budgetFit,
    urgency,
    serviceFit,
    decisionAuthority,
    companySize,
    profileCompleteness,
    total,
  };
}

/** The lower bound identifies the range: "$1,000 – $3,000" also contains "$3,000". */
export function parseBudgetRange(label: string): { budgetMin?: number; budgetMax?: number; estimatedValue?: number } {
  const text = label.toLowerCase();
  const amount = /[$€]\s?(\d[\d,]*)|\b(\d[\d,]{3,})/.exec(text);
  if (!amount) return {};
  const first = Number((amount[1] ?? amount[2]).replace(/,/g, ""));
  if (text.includes("less than")) return { budgetMin: 0, budgetMax: 1000, estimatedValue: 800 };
  if (first >= 10000) return { budgetMin: 10000, budgetMax: 25000, estimatedValue: 15000 };
  if (first >= 5000) return { budgetMin: 5000, budgetMax: 10000, estimatedValue: 7500 };
  if (first >= 3000) return { budgetMin: 3000, budgetMax: 5000, estimatedValue: 4000 };
  if (first >= 1000) return { budgetMin: 1000, budgetMax: 3000, estimatedValue: 2000 };
  return { budgetMin: 0, budgetMax: 1000, estimatedValue: 800 };
}
