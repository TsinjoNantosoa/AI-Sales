import type { Lead, Message } from "@/types";
import { USE_MOCKS } from "@/lib/constants";
import { getPublicSession } from "@/lib/publicSession";
import {
  CLOSING_REPLIES,
  INFO_REPLY,
  BOOK_REPLY,
  QUESTIONS,
  isBookingRequest,
  isHandoffRequest,
  nextMessage,
  openingMessage,
  quickRepliesFor,
  stepFromMessage,
} from "@/lib/qualificationFlow";
import { conversationService } from "@/services/conversationService";
import { leadService } from "@/services/leadService";
import { publicService } from "@/services/publicService";

export interface ChatSession {
  lead: Lead;
  conversationId: string;
  messages: Message[];
  /** Index of the question in progress. */
  step: number;
  quickReplies: string[];
}

export interface ChatTurn {
  lead: Lead;
  reply: string;
  step: number;
  quickReplies: string[];
}

async function openDemoChat(leadId: string): Promise<ChatSession> {
  const [lead, conversation] = await Promise.all([
    leadService.getLead(leadId),
    conversationService.getOrCreateForLead(leadId),
  ]);
  const messages: Message[] = [...(conversation.messages ?? [])];
  if (!messages.some((m) => m.sender === "ai")) {
    messages.push(await conversationService.sendMessage(conversation.id, openingMessage(lead), "ai"));
  }
  const step = stepFromMessage(messages.filter((m) => m.sender === "ai").at(-1)?.content);
  return {
    lead,
    conversationId: conversation.id,
    messages,
    step,
    quickReplies: conversation.humanHandoffRequested ? [] : quickRepliesFor(step, lead.temperature),
  };
}

async function answerDemoChat(session: ChatSession, text: string): Promise<ChatTurn> {
  const { lead, conversationId, step } = session;
  const question = QUESTIONS[step];
  const suggested = question?.quickReplies.includes(text.trim()) ?? false;

  const say = async (reply: string, quickReplies: string[]): Promise<ChatTurn> => {
    await conversationService.sendMessage(conversationId, text, "user");
    await conversationService.sendMessage(conversationId, reply, "ai");
    return { lead, reply, step, quickReplies };
  };

  if (!suggested && isHandoffRequest(text)) {
    const turn = await say("Of course. A specialist from our team will take over this conversation.", []);
    await conversationService.requestHandoff(conversationId);
    return turn;
  }
  if (!suggested && isBookingRequest(text)) {
    return say("With pleasure — pick the time that suits you best.", [BOOK_REPLY]);
  }
  if (!question) {
    return text === INFO_REPLY
      ? say(`Of course. Our team will send the details to ${lead.email}.`, [BOOK_REPLY])
      : say("No problem. Your answers are saved, and you can book a call whenever you are ready.", [BOOK_REPLY]);
  }

  const result = await conversationService.applyQualification(lead.id, conversationId, step, text);
  const nextStep = step + 1;
  const reply = nextMessage(nextStep, result.score, result.temperature, result.becameHot);
  await conversationService.sendMessage(conversationId, reply, "ai");
  return {
    lead: result.lead,
    reply,
    step: nextStep,
    quickReplies: QUESTIONS[nextStep] ? quickRepliesFor(nextStep, result.temperature) : CLOSING_REPLIES,
  };
}

/** Visitor chat: one interface for the API and for the browser-only demo. */
export const chatService = {
  async open(leadId: string): Promise<ChatSession> {
    if (USE_MOCKS) return openDemoChat(leadId);
    if (!getPublicSession()?.publicToken) throw new Error("Missing public session");
    const [lead, conversation] = await Promise.all([
      publicService.getLead(leadId),
      publicService.getOrCreateConversation(leadId),
    ]);
    return {
      lead,
      conversationId: conversation.id,
      messages: conversation.messages ?? [],
      step: conversation.qualification.nextStep,
      quickReplies: conversation.qualification.quickReplies,
    };
  },

  async answer(session: ChatSession, text: string): Promise<ChatTurn> {
    if (USE_MOCKS) return answerDemoChat(session, text);
    const result = await publicService.qualify(
      session.conversationId,
      session.step,
      text,
      session.lead.id
    );
    return {
      lead: result.lead,
      reply: result.assistantMessage.content,
      step: result.qualification.nextStep,
      quickReplies: result.qualification.quickReplies,
    };
  },
};
