import { useState } from "react";
import { beforeEach, describe, expect, it } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { LeadFormModal } from "@/components/leads/LeadFormModal";
import { getDatabase, resetDatabase } from "@/mocks/mockRepository";
import { leadService } from "@/services/leadService";
import type { Lead } from "@/types";

function Form({ lead }: { lead?: Lead }) {
  const [open, setOpen] = useState(true);
  return (
    <QueryClientProvider client={new QueryClient()}>
      <button onClick={() => setOpen(true)}>Open the form</button>
      <LeadFormModal open={open} onOpenChange={setOpen} lead={lead} />
    </QueryClientProvider>
  );
}

const stored = (id: string) => getDatabase().leads.find((l) => l.id === id)!;
const type = (placeholder: string, value: string) =>
  fireEvent.change(screen.getByPlaceholderText(placeholder), { target: { value } });
const openTab = (name: string) => fireEvent.mouseDown(screen.getByRole("tab", { name }), { button: 0 });
const save = (name: string) => fireEvent.click(screen.getByRole("button", { name }));
const closed = () => waitFor(() => expect(screen.queryByRole("dialog")).toBeNull(), { timeout: 3000 });

describe("lead form of the CRM", () => {
  beforeEach(() => resetDatabase());

  it("keeps the score when only the phone changes", async () => {
    const before = stored("l8");
    render(<Form lead={before} />);
    type("+1 555 000 0000", "+61 2 5550 0100");
    save("Save Changes");
    await closed();
    expect(stored("l8")).toMatchObject({
      phone: "+61 2 5550 0100",
      score: before.score,
      temperature: before.temperature,
    });
  });

  it("saves a lead whose answers are still unknown", async () => {
    // As the API sends it
    const lead = { ...stored("l8"), phone: null, timeline: null, companySize: null } as unknown as Lead;
    render(<Form lead={lead} />);
    type("ABC Consulting", "Pacific Tech Group");
    save("Save Changes");
    await closed();
    expect(stored("l8").companyName).toBe("Pacific Tech Group");
  });

  it("does not turn an empty budget into zero", async () => {
    render(<Form lead={{ ...stored("l8"), budgetMin: null, budgetMax: null }} />);
    type("ABC Consulting", "Pacific Tech Group");
    type("3500", "");
    save("Save Changes");
    await closed();
    const { companyName, budgetMax, estimatedValue } = stored("l8");
    expect({ companyName, budgetMax: budgetMax ?? null, estimatedValue }).toEqual({
      companyName: "Pacific Tech Group",
      budgetMax: null,
      estimatedValue: null,
    });
  });

  it("adds what is typed under Notes to the notes of the lead", async () => {
    render(<Form lead={stored("l8")} />);
    openTab("Assignment");
    type("Internal notes...", "Prefers a call in the morning");
    save("Save Changes");
    await closed();
    const notes = await leadService.getNotes("l8");
    expect(notes.map((n) => n.content)).toContain("Prefers a call in the morning");
  });

  it("starts empty for each new lead", async () => {
    render(<Form />);
    type("+1 555 000 0000", "+33 1 42 00 00 00");
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await closed();
    fireEvent.click(screen.getByText("Open the form"));
    expect(screen.getByPlaceholderText("+1 555 000 0000")).toHaveValue("");
  });
});
