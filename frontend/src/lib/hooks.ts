import { useEffect, useState } from "react";
import type { QueryInput } from "../types";
import { isTemplate } from "./templates";

export function useMediaQuery(query: string): boolean {
  const [matches, setMatches] = useState(() =>
    typeof window === "undefined" ? false : window.matchMedia(query).matches,
  );
  useEffect(() => {
    const mql = window.matchMedia(query);
    const onChange = () => setMatches(mql.matches);
    onChange();
    mql.addEventListener("change", onChange);
    return () => mql.removeEventListener("change", onChange);
  }, [query]);
  return matches;
}

/** Re-renders once per second while `active`, for elapsed-time displays. */
export function useElapsedSeconds(startedAt: number | null): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (startedAt === null) return;
    setNow(Date.now());
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [startedAt]);
  return startedAt === null ? 0 : Math.max(0, Math.floor((now - startedAt) / 1000));
}

/* ------------------------------------------------------------------ */
/* URL state                                                           */
/*                                                                     */
/* ?template=&topic=&unit=&threshold=  the submitted query (push)      */
/* &answer=N                           selected answer, 1-based        */
/* ------------------------------------------------------------------ */

export interface UrlState {
  input: QueryInput | null;
  /** 0-based answer index, or null. */
  answer: number | null;
}

export function readUrlState(): UrlState {
  const params = new URLSearchParams(window.location.search);
  const template = params.get("template");
  const answerRaw = Number.parseInt(params.get("answer") ?? "", 10);
  return {
    input: isTemplate(template)
      ? {
          template,
          topic: params.get("topic") ?? "",
          unit: params.get("unit") ?? "",
          threshold: params.get("threshold") ?? "",
        }
      : null,
    answer: Number.isFinite(answerRaw) && answerRaw >= 1 ? answerRaw - 1 : null,
  };
}

export function urlFor(input: QueryInput | null, answer: number | null = null): string {
  if (!input) return window.location.pathname;
  const params = new URLSearchParams();
  params.set("template", input.template);
  if (input.topic.trim()) params.set("topic", input.topic.trim());
  if (input.unit.trim()) params.set("unit", input.unit.trim());
  if (input.threshold.trim()) params.set("threshold", input.threshold.trim());
  if (answer !== null) params.set("answer", String(answer + 1));
  return `${window.location.pathname}?${params.toString()}`;
}

export function pushUrl(input: QueryInput | null, answer: number | null = null): void {
  const next = urlFor(input, answer);
  if (next !== `${window.location.pathname}${window.location.search}`) {
    window.history.pushState({ scope: true }, "", next);
  }
}

export function replaceUrl(input: QueryInput | null, answer: number | null = null): void {
  window.history.replaceState(window.history.state, "", urlFor(input, answer));
}
