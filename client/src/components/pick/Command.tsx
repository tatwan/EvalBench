import { useState } from "react";

/** A command to run in a terminal, and a button that copies it. */
export function Command({ text }: { text: string }) {
  const [said, setSaid] = useState("Copy");
  const copy = () => navigator.clipboard?.writeText(text).then(() => setSaid("Copied"), () => setSaid("Select and copy"));
  return (
    <div className="cmdline">
      <code className="mono">{text}</code>
      <button type="button" className="btn b-line" aria-label={`${said}: ${text}`} onClick={copy}>{said}</button>
    </div>
  );
}
