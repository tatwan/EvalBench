/** The companies whose models can be compared with yours, or can judge answers. */
import type { CloudModel, KeyState } from "./api";

export const PROVIDERS = [
  { id: "openai", name: "OpenAI", looks: "sk-…" },
  { id: "anthropic", name: "Anthropic", looks: "sk-ant-…" },
  { id: "gemini", name: "Google Gemini", looks: "AIza…" },
  { id: "grok", name: "xAI Grok", looks: "xai-…" },
  { id: "groq", name: "Groq", looks: "gsk_…" },
  { id: "openrouter", name: "OpenRouter", looks: "sk-or-…" },
] as const;
export const providerName = (id: string) => PROVIDERS.find((p) => p.id === id)?.name ?? id;

/** The name a company knows, without the company: "openai::name" is "name". A local name stays as it is. */
export const withoutCompany = (ref: string) => PROVIDERS.reduce((name, p) => (name === ref && ref.startsWith(`${p.id}::`) ? ref.slice(p.id.length + 2) : name), ref);

/** In one or two words, for the line that stands for a company. */
export const STATE_WORDS: Record<KeyState, string> = {
  no_key: "No key", unchecked: "Not checked yet", works: "Works", refused: "Refused", no_credit: "No credit", not_allowed: "Not allowed",
  no_model: "Problem", private: "Problem", busy: "Busy", offline: "Not reached", other: "Problem",
};
/** Someone has to do something before this key can be used. */
export const needsYou = (state: KeyState) => ["refused", "no_credit", "not_allowed"].includes(state);

const money = (dollars: number) => (dollars === 0 ? "$0" : dollars < 0.01 ? "under $0.01" : `$${dollars.toFixed(2)}`);
export const priceWords = (price: CloudModel["price"]) => (!price ? "" : price[0] + price[1] === 0 ? "Free" : `${money(price[0])} in, ${money(price[1])} out`);

export const monthWords = (seconds: number | null) => (seconds ? new Date(seconds * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");
export function whenWords(at: string): string {
  const then = new Date(at), time = then.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  return then.toDateString() === new Date().toDateString() ? `today at ${time}` : `on ${then.toLocaleDateString("en-GB", { day: "numeric", month: "long" })} at ${time}`;
}

/** Those whose name has every word that was typed. */
export function matching<T extends { id: string; label: string }>(models: T[], typed: string): T[] {
  const words = typed.toLowerCase().split(/\s+/).filter(Boolean);
  return models.filter((m) => words.every((w) => `${m.label} ${m.id}`.toLowerCase().includes(w)));
}

/** A setting that holds JSON, or `otherwise` when there is none or it cannot be read. */
export function jsonIn<T>(value: string | null | undefined, otherwise: T): T {
  try {
    return value ? JSON.parse(value) : otherwise;
  } catch {
    return otherwise;
  }
}
