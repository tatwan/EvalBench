import type { ReactNode } from "react";

/** What failed, what it means for the result, and one way forward. `calm`: nothing failed, so it is not read out at once. */
export function Alert({ children, action, calm }: { children: ReactNode; action?: ReactNode; calm?: boolean }) {
  return <div className="alert" role={calm ? undefined : "alert"}><span>{children}</span>{action}</div>;
}
