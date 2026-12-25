import type { PipelineMetric } from "@/types";

/**
 * Leads that reached each stage. A lead now in negotiation also went through the stages
 * before it, so each stage counts its own leads and those further along. Lost leads left
 * the funnel at an unknown stage and are not part of it.
 */
export function cumulativeFunnel(stages: PipelineMetric[]): PipelineMetric[] {
  const active = stages.filter((stage) => stage.status !== "LOST");
  return active.map((stage, index) => {
    const reached = active.slice(index);
    return {
      ...stage,
      count: reached.reduce((sum, s) => sum + s.count, 0),
      value: reached.reduce((sum, s) => sum + (s.value ?? 0), 0),
    };
  });
}
