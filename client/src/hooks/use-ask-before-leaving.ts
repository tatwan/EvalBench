import { useEffect, useRef, useState } from "react";
import { useLocation } from "wouter";

/**
 * While there is something unsaved, a link, the back button and closing the page all ask first.
 * `leaving` is set while the question is open: call `leave` or `stay`.
 */
export function useAskBeforeLeaving(unsaved: boolean) {
  const [, navigate] = useLocation();
  const [leaving, setLeaving] = useState<{ go: () => void } | null>(null);
  const trapped = useRef(false), off = useRef(false);

  useEffect(() => {
    if (!unsaved) return;
    // The back button cannot be stopped. So it first leads to this same page, and asks there.
    const trap = () => window.history.pushState(null, "", window.location.href);
    if (!trapped.current) trap();
    trapped.current = true;
    const closing = (e: BeforeUnloadEvent) => { if (!off.current) e.preventDefault(); };
    const back = () => {
      if (off.current) return;
      trap(); // at once, so that a second press asks again too
      setLeaving({ go: () => window.history.go(-2) });
    };
    const click = (e: MouseEvent) => {
      const link = (e.target as Element).closest?.("a[href]") as HTMLAnchorElement | null;
      if (!link || link.target === "_blank" || e.metaKey || e.ctrlKey || e.shiftKey || link.origin !== window.location.origin) return;
      e.preventDefault();
      e.stopPropagation();
      setLeaving({ go: () => navigate(link.pathname + link.search) });
    };
    window.addEventListener("beforeunload", closing);
    window.addEventListener("popstate", back);
    document.addEventListener("click", click, true);
    return () => {
      window.removeEventListener("beforeunload", closing);
      window.removeEventListener("popstate", back);
      document.removeEventListener("click", click, true);
    };
  }, [unsaved, navigate]);

  return {
    leaving: leaving !== null,
    ask: (go: () => void) => (unsaved ? setLeaving({ go }) : go()),
    leave: () => { off.current = true; leaving?.go(); },
    stay: () => setLeaving(null),
  };
}
