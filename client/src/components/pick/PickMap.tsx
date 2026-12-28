import { useMemo } from "react";
import { useWidth } from "@/hooks/use-width";
import type { RunSheet, Verdict } from "@/lib/api";
import type { Asked } from "@/lib/live-run";
import { axes, barLabel, placeDots } from "@/lib/map-layout";
import { shortName, sizeWords, speedWords } from "@/lib/verdict-words";

export function PickMap({ sheet, verdict, isOut, live = false, current }: {
  sheet: RunSheet; verdict: Verdict; isOut: (modelId: number) => boolean; live?: boolean; current?: Asked;
}) {
  const width = useWidth();
  const { at, dots, bar } = useMemo(() => {
    const dots = placeDots(sheet, verdict, width, live);
    return { at: axes(sheet, width), dots, bar: verdict.barCount ? barLabel(sheet, verdict, dots, width) : null };
  }, [sheet, verdict, width, live]);
  const models = new Map(sheet.models.map((m) => [m.id, m]));
  const waiting = dots.some((d) => d.reach !== undefined);
  const speedKnown = sheet.models.some((m) => m.tps), unit = sheet.models[0]?.speedUnit ?? "tokens";

  return (
    <figure className="map">
      <figcaption>
        {waiting ? "Dashed: how far up a model could go if its unclear answers are right." : "Up is more accurate. Right is faster. Bigger dot, bigger model."}
      </figcaption>
      <svg viewBox="0 0 640 400" role="img" aria-label="Right answers against speed for each model. The table below has the same numbers.">
        {at.rights.map((n) => (
          <g key={n}>
            <line x1={at.left} x2={at.right} y1={at.y(n)} y2={at.y(n)} />
            <text x={at.left - 10} y={at.y(n) + 4} textAnchor="end">{n}</text>
          </g>
        ))}
        {speedKnown && at.speeds.map((n) => <text key={n} x={at.x(n)} y={368} textAnchor="middle">{n}</text>)}
        <text x={at.right} y={394} textAnchor="end">{unit} per second</text>
        {bar && (
          <>
            <line className="bar" x1={at.left} x2={at.right} y1={at.y(verdict.barCount)} y2={at.y(verdict.barCount)} />
            <text className="barl" x={bar.x} y={bar.y} textAnchor={bar.anchor}>your bar</text>
          </>
        )}
        {[...dots].sort((a, b) => b.r - a.r).map((dot) => {
          const m = models.get(dot.modelId)!;
          const look = ["pt", m.cloud && "cl", verdict.pick === m.id && "best", isOut(m.id) && "out", current?.modelId === m.id && "now"].filter(Boolean).join(" ");
          return (
            <g key={m.id} className={look} data-model={m.id} style={{ transform: `translate(${dot.x}px, ${dot.y}px)` }}>
              <title>{[shortName(m.name), speedWords(m), m.sizeGb ? sizeWords(m.sizeGb) : m.cloud ? "cloud" : null].filter(Boolean).join(", ")}</title>
              {dot.reach !== undefined && (
                <>
                  <line className="reach" x1={0} x2={0} y1={-dot.r} y2={dot.reach - dot.y} />
                  <circle className="ghost" cy={dot.reach - dot.y} r={dot.r} />
                </>
              )}
              <circle r={dot.r} />
              {dot.label && <text className="nm" x={dot.label.x - dot.x} y={dot.label.y - dot.y} textAnchor={dot.label.anchor}>{dot.label.text}</text>}
            </g>
          );
        })}
      </svg>
    </figure>
  );
}
