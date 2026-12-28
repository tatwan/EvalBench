import type { ReactNode } from "react";

/** What failed, what it means for the result, and one way forward. */
export function Alert({ children, action }: { children: ReactNode; action?: ReactNode }) {
  return <div className="alert" role="alert"><span>{children}</span>{action}</div>;
}
