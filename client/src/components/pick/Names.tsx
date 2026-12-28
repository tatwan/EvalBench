import { shortName } from "@/lib/verdict-words";

/** A sentence with every model's name set in the type that names have. */
export function Names({ text, models }: { text: string; models: { name: string }[] }) {
  const names = models.map((m) => shortName(m.name)).filter(Boolean).sort((a, b) => b.length - a.length);
  if (!names.length) return <>{text}</>;
  const found = new RegExp(`(${names.map((n) => n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`);
  return <>{text.split(found).map((part, i) => (i % 2 ? <span key={i} className="mono">{part}</span> : part))}</>;
}
