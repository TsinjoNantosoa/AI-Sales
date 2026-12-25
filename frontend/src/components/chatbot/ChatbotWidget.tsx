import { useState, useRef, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { X, Minimize2, Send, User, Loader2, UserCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { BrandMark } from "@/components/common/BrandMark";
import { cn } from "@/lib/utils";
import { BOOK_REPLY, CLOSING_REPLIES, INFO_REPLY, QUESTIONS, isBookingRequest } from "@/lib/qualificationFlow";

interface ChatMessage {
  id: string;
  content: string;
  sender: "user" | "ai";
  timestamp: Date;
  quickReplies?: string[];
}

const QUALIFICATION_FLOW = [
  {
    message: "Hello! I'm Ava, your AI Sales Assistant.\nHow can I help you today?",
    quickReplies: ["Automate lead qualification", "Connect my CRM", "Book a meeting", "Ask a question"],
  },
  ...QUESTIONS.slice(1),
  {
    message: "Based on our conversation, I recommend booking a discovery call with our team.",
    quickReplies: CLOSING_REPLIES,
  },
];

function TypingIndicator() {
  return (
    <div className="flex items-end gap-2">
      <div className="h-6 w-6 rounded-full bg-slate-900 flex items-center justify-center shrink-0 overflow-hidden p-0.5">
        <BrandMark size="sm" className="h-4 w-4" priority />
      </div>
      <div className="bg-muted rounded-2xl rounded-bl-sm px-4 py-3 flex items-center gap-1">
        <span className="typing-dot h-1.5 w-1.5 rounded-full bg-muted-foreground" />
        <span className="typing-dot h-1.5 w-1.5 rounded-full bg-muted-foreground" />
        <span className="typing-dot h-1.5 w-1.5 rounded-full bg-muted-foreground" />
      </div>
    </div>
  );
}

export function ChatbotWidget() {
  const navigate = useNavigate();
  const [isOpen, setIsOpen] = useState(false);
  const [isMinimized, setIsMinimized] = useState(false);
  const [flowStep, setFlowStep] = useState(0);
  const [messages, setMessages] = useState<ChatMessage[]>([
    {
      id: "1",
      content: QUALIFICATION_FLOW[0].message,
      sender: "ai",
      timestamp: new Date(),
      quickReplies: QUALIFICATION_FLOW[0].quickReplies,
    },
  ]);
  const [input, setInput] = useState("");
  const [isTyping, setIsTyping] = useState(false);
  const [qualificationProgress, setQualificationProgress] = useState(10);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, isTyping]);

  const goToChatOrBook = (text: string) => {
    const leadId = sessionStorage.getItem("publicLeadId");
    if (isBookingRequest(text)) {
      navigate(leadId ? `/book?leadId=${leadId}` : "/book");
      return true;
    }
    if (text === INFO_REPLY) {
      navigate("/request-demo");
      return true;
    }
    return false;
  };

  const sendMessage = async (text: string) => {
    if (!text.trim()) return;
    if (goToChatOrBook(text)) return;

    const userMsg: ChatMessage = {
      id: Date.now().toString(),
      content: text,
      sender: "user",
      timestamp: new Date(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setInput("");
    setIsTyping(true);

    const nextStep = Math.min(flowStep + 1, QUALIFICATION_FLOW.length - 1);
    setFlowStep(nextStep);
    setQualificationProgress(Math.min(10 + nextStep * 15, 95));

    await new Promise((r) => setTimeout(r, 700));
    setIsTyping(false);

    const step =
      flowStep === QUALIFICATION_FLOW.length - 1
        ? { message: "No problem. I'm here whenever you need me.", quickReplies: [BOOK_REPLY] }
        : QUALIFICATION_FLOW[nextStep];
    setMessages((prev) => [
      ...prev,
      {
        id: (Date.now() + 1).toString(),
        content: step.message,
        sender: "ai",
        timestamp: new Date(),
        quickReplies: step.quickReplies,
      },
    ]);
  };

  return (
    <>
      {!isOpen && (
        <button
          type="button"
          data-chatbot
          aria-label="Open AI Sales Assistant"
          aria-expanded={false}
          onClick={() => {
            setIsOpen(true);
            setIsMinimized(false);
            setFlowStep(0);
            setMessages([
              {
                id: "1",
                content: QUALIFICATION_FLOW[0].message,
                sender: "ai",
                timestamp: new Date(),
                quickReplies: QUALIFICATION_FLOW[0].quickReplies,
              },
            ]);
            setQualificationProgress(10);
          }}
          className="fixed bottom-4 right-4 sm:bottom-6 sm:right-6 z-50 h-14 w-14 rounded-full bg-slate-900 text-white shadow-lg ring-1 ring-white/20 flex items-center justify-center hover:bg-slate-800 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
        >
          <BrandMark size="md" className="h-6 w-6" priority />
          <span className="absolute -top-0.5 -right-0.5 h-3 w-3 bg-emerald-500 rounded-full border-2 border-background" aria-hidden="true" />
        </button>
      )}

      {isOpen && (
        <div
          className={cn(
            "fixed bottom-4 right-4 sm:bottom-6 sm:right-6 z-50 w-[360px] max-w-[calc(100vw-2rem)] max-h-[min(520px,70vh)] bg-card rounded-2xl shadow-lg border border-border flex flex-col transition-all duration-200",
            isMinimized ? "h-[64px] max-h-[64px]" : "h-[520px]"
          )}
        >
          <div className="flex items-center gap-3 p-4 border-b border-border rounded-t-2xl bg-primary text-primary-foreground">
            <div className="h-8 w-8 rounded-full bg-white/20 flex items-center justify-center overflow-hidden p-1">
              <BrandMark size="sm" className="h-5 w-5" priority />
            </div>
            <div className="flex-1">
              <p className="text-sm font-semibold">Ava</p>
              <div className="flex items-center gap-1">
                <span className="h-1.5 w-1.5 rounded-full bg-green-400" />
                <p className="text-xs opacity-90">AI Sales Assistant · Online</p>
              </div>
            </div>
            <div className="flex items-center gap-1">
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7 text-white/80 hover:text-white hover:bg-white/10"
                onClick={() => setIsMinimized(!isMinimized)}
                aria-label="Minimize chat"
              >
                <Minimize2 className="h-3.5 w-3.5" />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                className="h-7 w-7 text-white/80 hover:text-white hover:bg-white/10"
                onClick={() => setIsOpen(false)}
                aria-label="Close AI Sales Assistant"
              >
                <X className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>

          {!isMinimized && (
            <>
              <div className="px-4 py-2 bg-muted/50 border-b border-border">
                <div className="flex items-center justify-between mb-1">
                  <span className="text-xs text-muted-foreground flex items-center gap-1">
                    <UserCheck className="h-3 w-3 text-primary" aria-hidden="true" />
                    Qualification progress
                  </span>
                  <span className="text-xs font-semibold text-primary">{qualificationProgress}%</span>
                </div>
                <div className="h-1.5 rounded-full bg-border overflow-hidden">
                  <div
                    className="h-full bg-primary rounded-full transition-all duration-500"
                    style={{ width: `${qualificationProgress}%` }}
                  />
                </div>
              </div>

              <div className="flex-1 overflow-y-auto p-4 space-y-3" aria-live="polite">
                {messages.map((msg) => (
                  <div key={msg.id}>
                    <div className={cn("flex items-end gap-2", msg.sender === "user" ? "flex-row-reverse" : "flex-row")}>
                      {msg.sender === "ai" ? (
                        <div className="h-6 w-6 rounded-full bg-slate-900 flex items-center justify-center shrink-0 overflow-hidden p-0.5">
                          <BrandMark size="sm" className="h-4 w-4" priority />
                        </div>
                      ) : (
                        <div className="h-6 w-6 rounded-full bg-muted flex items-center justify-center shrink-0">
                          <User className="h-3 w-3 text-muted-foreground" />
                        </div>
                      )}
                      <div
                        className={cn(
                          "max-w-[240px] rounded-2xl px-3 py-2 text-sm whitespace-pre-wrap",
                          msg.sender === "ai"
                            ? "bg-muted text-foreground rounded-bl-sm"
                            : "bg-primary text-primary-foreground rounded-br-sm"
                        )}
                      >
                        {msg.content}
                      </div>
                    </div>
                    {msg.quickReplies && msg === messages[messages.length - 1] && (
                      <div className="flex flex-wrap gap-1.5 mt-2 ml-8">
                        {msg.quickReplies.map((reply) => (
                          <button
                            key={reply}
                            type="button"
                            onClick={() => void sendMessage(reply)}
                            className="text-xs px-2.5 py-1 rounded-md border border-border text-foreground hover:bg-muted transition-colors"
                          >
                            {reply}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
                {isTyping && <TypingIndicator />}
                <div ref={messagesEndRef} />
              </div>

              <div className="p-3 border-t border-border">
                <div className="flex items-center gap-2">
                  <Input
                    value={input}
                    onChange={(e) => setInput(e.target.value)}
                    placeholder="Type a message..."
                    className="text-sm h-9"
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        void sendMessage(input);
                      }
                    }}
                  />
                  <Button
                    size="icon"
                    className="h-9 w-9 shrink-0"
                    onClick={() => void sendMessage(input)}
                    disabled={!input.trim() || isTyping}
                    aria-label="Send"
                  >
                    {isTyping ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
                  </Button>
                </div>
                <p className="text-[10px] text-muted-foreground text-center mt-2">
                  Prefer a full conversation?{" "}
                  <button
                    type="button"
                    className="text-primary hover:underline"
                    onClick={() => {
                      const leadId = sessionStorage.getItem("publicLeadId");
                      navigate(leadId ? `/chat?leadId=${leadId}` : "/request-demo");
                    }}
                  >
                    Open chat page
                  </button>
                </p>
              </div>
            </>
          )}
        </div>
      )}
    </>
  );
}
