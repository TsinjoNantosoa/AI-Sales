import { useState, useRef, useEffect } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { Send, User, Loader2, Gauge, ArrowLeft, Calendar } from "lucide-react";
import { BrandMark } from "@/components/common/BrandMark";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { chatService, type ChatSession } from "@/services/chatService";
import { QUESTIONS, isBookingRequest } from "@/lib/qualificationFlow";
import { getPublicLeadId } from "@/lib/publicSession";
import { UserAvatar } from "@/components/common/Avatar";
import type { Message } from "@/types";
import { toast } from "sonner";

interface ChatMessage {
  id: string;
  content: string;
  sender: Message["sender"];
  senderName?: string;
}

const toChatMessages = (messages: Message[]): ChatMessage[] =>
  messages.map(({ id, content, sender, senderName }) => ({ id, content, sender, senderName }));

export function ChatPage() {
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const leadId =
    params.get("leadId") || getPublicLeadId() || sessionStorage.getItem("publicLeadId") || "";

  const [session, setSession] = useState<ChatSession | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [isTyping, setIsTyping] = useState(false);
  const [loading, setLoading] = useState(true);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  /** Counts the visitor's messages, to drop a refresh that started before one of them. */
  const turnRef = useRef(0);

  const lead = session?.lead ?? null;
  const score = lead?.score ?? 0;
  const quickReplies = session?.quickReplies ?? [];
  const canBook = lead?.temperature === "HOT" || (session?.step ?? 0) >= QUESTIONS.length;

  useEffect(() => {
    if (!leadId) {
      setLoading(false);
      return;
    }
    let active = true;
    chatService
      .open(leadId)
      .then((opened) => {
        if (!active) return;
        setSession(opened);
        setMessages(toChatMessages(opened.messages));
      })
      .catch(() => {
        if (active) toast.error("Lead not found. Please submit a demo request first.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [leadId]);

  // A salesperson can answer at any time from the CRM: bring in what they write
  const conversationId = session?.conversationId;
  const withPerson = session?.withPerson ?? false;
  useEffect(() => {
    if (!conversationId || isTyping) return;
    const timer = setInterval(async () => {
      const turn = turnRef.current;
      const fresh = await chatService.open(leadId).catch(() => null);
      if (!fresh || turn !== turnRef.current) return;
      setSession(fresh);
      setMessages((prev) =>
        prev.length === fresh.messages.length ? prev : toChatMessages(fresh.messages)
      );
    }, withPerson ? 4000 : 10000);
    return () => clearInterval(timer);
  }, [conversationId, isTyping, leadId, withPerson]);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isTyping]);

  const sendMessage = async (text: string) => {
    const content = text.trim();
    if (!content || !session || isTyping) return;
    turnRef.current += 1;

    setMessages((prev) => [...prev, { id: crypto.randomUUID(), content, sender: "user" }]);
    setInput("");
    setIsTyping(true);
    try {
      const turn = await chatService.answer(session, content);
      const { reply, ...progress } = turn;
      if (reply !== null) {
        setMessages((prev) => [...prev, { id: crypto.randomUUID(), content: reply, sender: "ai" }]);
      }
      setSession({ ...session, ...progress });
      if (turn.lead.temperature === "HOT" && session.lead.temperature !== "HOT") {
        toast.success("You're now a hot lead — booking recommended!");
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Chat error");
    } finally {
      setIsTyping(false);
    }
  };

  const handleQuickReply = (reply: string) => {
    if (isBookingRequest(reply)) {
      navigate(`/book?leadId=${leadId}`);
      return;
    }
    void sendMessage(reply);
  };

  if (!leadId) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6">
        <div className="text-center max-w-md">
          <h1 className="text-xl font-bold mb-2">No lead linked</h1>
          <p className="text-muted-foreground mb-4">Please submit a demo request first so we can personalize the conversation.</p>
          <Link to="/request-demo"><Button>Request a Demo</Button></Link>
        </div>
      </div>
    );
  }

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-primary" />
      </div>
    );
  }

  return (
    <div className="h-[100dvh] bg-muted/30 flex flex-col">
      <header className="border-b bg-card px-4 py-3 flex items-center gap-3">
        <Link to="/" className="text-muted-foreground hover:text-foreground">
          <ArrowLeft className="h-5 w-5" />
        </Link>
        <div className="h-9 w-9 rounded-full bg-slate-900 flex items-center justify-center overflow-hidden p-1">
          <BrandMark size="sm" className="h-5 w-5" />
        </div>
        <div className="flex-1 min-w-0">
          <p className="font-semibold text-sm">Ava · AI Sales Assistant</p>
          <p className="text-xs text-muted-foreground truncate">
            {lead ? `${lead.firstName} ${lead.lastName} · ${lead.companyName}` : "Qualification chat"}
          </p>
        </div>
        {canBook && (
          <Button size="sm" onClick={() => navigate(`/book?leadId=${leadId}`)}>
            <Calendar className="h-4 w-4 mr-1" /> Book
          </Button>
        )}
      </header>

      <div className="px-4 py-2 bg-card border-b">
        <div className="flex items-center justify-between mb-1 max-w-2xl mx-auto">
          <span className="text-xs text-muted-foreground flex items-center gap-1">
            <Gauge className="h-3 w-3 text-primary" aria-hidden="true" /> Lead score
          </span>
          <span className="text-xs font-semibold text-primary">{score}/100</span>
        </div>
        <div className="h-1.5 rounded-full bg-border overflow-hidden max-w-2xl mx-auto">
          <div className="h-full bg-primary rounded-full transition-all" style={{ width: `${score}%` }} />
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-4">
        <div className="max-w-2xl mx-auto space-y-3">
          {messages.map((msg) => (
            <div key={msg.id}>
              <div className={cn("flex items-end gap-2", msg.sender === "user" ? "flex-row-reverse" : "flex-row")}>
                {msg.sender === "agent" ? (
                  <UserAvatar
                    firstName={msg.senderName?.split(" ")[0] || "Sales"}
                    lastName={msg.senderName?.split(" ")[1] || ""}
                    id={msg.senderName || "agent"}
                    size="sm"
                  />
                ) : (
                  <div className={cn(
                    "h-7 w-7 rounded-full flex items-center justify-center shrink-0 overflow-hidden",
                    msg.sender === "ai" ? "bg-slate-900 p-0.5" : "bg-muted"
                  )}>
                    {msg.sender === "ai" ? (
                      <BrandMark size="sm" className="h-4 w-4" />
                    ) : (
                      <User className="h-3.5 w-3.5" />
                    )}
                  </div>
                )}
                <div className={cn(
                  "max-w-[80%] rounded-2xl px-3 py-2 text-sm whitespace-pre-wrap",
                  msg.sender === "user" ? "bg-primary text-primary-foreground rounded-br-sm" : "bg-card border rounded-bl-sm"
                )}>
                  {msg.sender === "agent" && (
                    <p className="text-[11px] font-semibold text-primary mb-0.5">
                      {msg.senderName || "Our team"}
                    </p>
                  )}
                  {msg.content}
                </div>
              </div>
              {msg.sender === "ai" && quickReplies.length > 0 && !isTyping && msg === messages[messages.length - 1] && (
                <div className="flex flex-wrap gap-1.5 mt-2 ml-9">
                  {quickReplies.map((reply) => (
                    <button
                      key={reply}
                      type="button"
                      onClick={() => handleQuickReply(reply)}
                      className="text-xs px-2.5 py-1 rounded-full border border-primary/30 text-primary hover:bg-primary hover:text-white transition-colors"
                    >
                      {reply}
                    </button>
                  ))}
                </div>
              )}
            </div>
          ))}
          {isTyping && (
            <div className="flex items-center gap-2 text-sm text-muted-foreground ml-9">
              <Loader2 className="h-4 w-4 animate-spin" /> Ava is typing…
            </div>
          )}
          <div ref={messagesEndRef} />
        </div>
      </div>

      <div className="border-t bg-card p-3">
        <div className="max-w-2xl mx-auto flex gap-2">
          <Input
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="Type a message..."
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                void sendMessage(input);
              }
            }}
          />
          <Button
            size="icon"
            onClick={() => void sendMessage(input)}
            disabled={!input.trim() || isTyping}
            aria-label="Send message"
          >
            <Send className="h-4 w-4" />
          </Button>
        </div>
      </div>
    </div>
  );
}
