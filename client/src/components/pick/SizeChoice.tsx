/** How big a model may be. Hidden when no limit would leave some of these models out and keep others. */
export function SizeChoice({ limits, value, onChange }: { limits: number[]; value: number | null; onChange: (maxGb: number | null) => void }) {
  if (!limits.length) return null;
  return (
    <fieldset className="lim">
      <legend>How big a model can you run?</legend>
      <div className="seg">
        {[null, ...[...limits].sort((a, b) => b - a)].map((limit) => (
          <label key={limit ?? "any"}>
            <input type="radio" name="limit" checked={value === limit} onChange={() => onChange(limit)} />
            {limit === null ? "Any size" : `Up to ${limit} GB`}
          </label>
        ))}
      </div>
    </fieldset>
  );
}
