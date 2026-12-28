import type { RunSheet } from "@/lib/api";
import { shortName } from "@/lib/verdict-words";

const LEFT = 14, WIDE = 606, R = 9;

/** Every answer as a dot from 0 to 100, a row for each model, and a line at its average. It is a picture: the words are beside it. */
export function ScoreStrip({ sheet, itemId, caption }: { sheet: RunSheet; itemId: number; caption: string }) {
  const lead = sheet.lead!, models = sheet.models.filter((m) => lead.values[m.id] != null);
  const row = models.length > 4 ? 76 : 96, bottom = models.length * row + 96 - row, x = (score: number) => LEFT + (score / 100) * WIDE;
  const average = (id: number) => lead.values[id]! * 100;
  return (
    <figure className="map">
      <figcaption>{caption}</figcaption>
      <svg className="strip" viewBox={`0 0 640 ${bottom + 46}`} role="img"
        aria-label={models.map((m) => `${shortName(m.name)}: average ${Math.round(average(m.id))} of 100`).join(". ")}>
        {([[0, "start", "0, nothing shared"], [50, "middle", "50"], [100, "end", "100, identical"]] as const).map(([at, anchor, text]) => (
          <g key={at}>
            <line x1={x(at)} x2={x(at)} y1={16} y2={bottom + 8} />
            <text x={x(at)} y={bottom + 36} textAnchor={anchor}>{text}</text>
          </g>
        ))}
        {models.map((m, i) => {
          const y = i * row + 66, near = new Map<number, number>();
          const dots = sheet.cells.filter((c) => c.modelId === m.id && c.score !== null).map((c) => {
            // Scores that are close would cover each other, so they fan out up and down.
            const score = c.score! * 100, bin = Math.round(score / 3), n = (near.get(bin) ?? 0) + 1;
            near.set(bin, n);
            const away = Math.min(14, Math.floor(n / 2) * 7);
            return { id: c.itemId, x: x(score), y: y + (n % 2 ? away : -away) };
          });
          return (
            <g key={m.id} data-model={m.id}>
              <text className="nm" x={LEFT} y={y - 32}>{shortName(m.name)}</text>
              {/* The chosen question last, so no other dot covers it. */}
              {dots.sort((a, b) => Number(a.id === itemId) - Number(b.id === itemId)).map((d) => (
                <circle key={d.id} className={d.id === itemId ? "sel" : undefined} cx={d.x} cy={d.y} r={R} />
              ))}
              <line className="avg" x1={x(average(m.id))} x2={x(average(m.id))} y1={y - 17} y2={y + 17} />
            </g>
          );
        })}
      </svg>
    </figure>
  );
}
