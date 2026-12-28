import { Fragment, type ReactNode } from "react";

const INLINE = /(`([^`]+)`|\*\*([^*]+)\*\*|\*([^*\s][^*]*)\*)/g;

function inline(text: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of Array.from(text.matchAll(INLINE))) {
    out.push(text.slice(last, m.index));
    out.push(m[2] ? <code key={m.index}>{m[2]}</code> : m[3] ? <strong key={m.index}>{m[3]}</strong> : <em key={m.index}>{m[4]}</em>);
    last = m.index + m[0].length;
  }
  return [...out, text.slice(last)];
}

const STARTS = /^(```|#{1,6}\s|>\s?|[-*]\s+|\d+[.)]\s+)/;

/** What a model wrote, with its headings, lists and code. Never read as HTML, and links stay plain text. */
export function Markdown({ text }: { text: string }) {
  const lines = text.split("\n"), out: ReactNode[] = [];
  let i = 0;
  const list = (mark: RegExp) => {
    const items: string[] = [];
    for (; i < lines.length && mark.test(lines[i].trim()); i++) items.push(lines[i].trim().replace(mark, ""));
    return items.map((item, n) => <li key={n}>{inline(item)}</li>);
  };
  while (i < lines.length) {
    const line = lines[i].trim(), key = i;
    if (!line) i++;
    else if (line.startsWith("```")) {
      const code: string[] = [];
      for (i++; i < lines.length && !lines[i].trim().startsWith("```"); i++) code.push(lines[i]);
      i++;
      out.push(<pre key={key}><code>{code.join("\n")}</code></pre>);
    } else if (/^#{1,6}\s/.test(line)) {
      out.push(<p key={key} className="hd">{inline(line.replace(/^#+\s*/, ""))}</p>);
      i++;
    } else if (line.startsWith(">")) {
      out.push(<blockquote key={key}>{inline(line.replace(/^>\s?/, ""))}</blockquote>);
      i++;
    } else if (/^[-*]\s+/.test(line)) out.push(<ul key={key}>{list(/^[-*]\s+/)}</ul>);
    else if (/^\d+[.)]\s+/.test(line)) out.push(<ol key={key} start={parseInt(line, 10)}>{list(/^\d+[.)]\s+/)}</ol>);
    else {
      const part: string[] = [];
      do part.push(lines[i++]); while (i < lines.length && lines[i].trim() && !STARTS.test(lines[i].trim()));
      out.push(<p key={key}>{part.map((p, n) => <Fragment key={n}>{n > 0 && <br />}{inline(p)}</Fragment>)}</p>);
    }
  }
  return <>{out}</>;
}
