/** The companies whose models can be compared with yours, or can judge answers. */
export const PROVIDERS = [
  { id: "openai", name: "OpenAI", looks: "sk-…" },
  { id: "anthropic", name: "Anthropic", looks: "sk-ant-…" },
  { id: "gemini", name: "Google Gemini", looks: "AIza…" },
  { id: "groq", name: "Groq", looks: "gsk_…" },
  { id: "grok", name: "xAI Grok", looks: "xai-…" },
] as const;
export type Provider = (typeof PROVIDERS)[number]["id"];
export const providerName = (id: string) => PROVIDERS.find((p) => p.id === id)?.name ?? id;

/** A setting that holds JSON, or `otherwise` when there is none or it cannot be read. */
export function jsonIn<T>(value: string | null | undefined, otherwise: T): T {
  try {
    return value ? JSON.parse(value) : otherwise;
  } catch {
    return otherwise;
  }
}
