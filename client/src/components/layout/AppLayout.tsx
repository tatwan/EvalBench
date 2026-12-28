import { useEffect, useRef, type ReactNode } from "react";
import { Link, useLocation } from "wouter";
import { Icon } from "@/components/pick/Icon";

const PLACES = [
  { href: "/", label: "Home", at: (path: string) => path === "/" },
  { href: "/runs", label: "Runs", at: (path: string) => path.startsWith("/runs") || path === "/compare" || path.startsWith("/arena") },
  { href: "/models", label: "Models", at: (path: string) => path.startsWith("/models") },
  { href: "/datasets", label: "Datasets", at: (path: string) => path.startsWith("/datasets") },
];

const current = (yes: boolean) => (yes ? "page" as const : undefined);

export function AppLayout({ children }: { children: ReactNode }) {
  const [path] = useLocation();
  const main = useRef<HTMLElement>(null);
  const before = useRef(path);

  // A new page starts at its top, and the keyboard starts there too. The first page leaves the focus alone.
  useEffect(() => {
    if (before.current === path) return;
    before.current = path;
    window.scrollTo(0, 0);
    main.current?.focus({ preventScroll: true });
  }, [path]);

  // Safari does not give a button the focus when it is clicked. Without this, a closed dialog could not give it back.
  useEffect(() => {
    const click = (e: MouseEvent) => {
      const button = (e.target as Element).closest?.("button");
      if (button && button !== document.activeElement) button.focus({ preventScroll: true });
    };
    document.addEventListener("click", click, true);
    return () => document.removeEventListener("click", click, true);
  }, []);

  return (
    <div className="app">
      <nav className="rail" aria-label="Main">
        <div className="brand"><Icon name="pulse" /><span>EvalBench</span></div>
        <Link href="/new" className="new" aria-current={current(path === "/new")}>New run</Link>
        {PLACES.map(({ href, label, at }) => (
          <Link key={href} href={href} aria-current={current(at(path))}>{label}</Link>
        ))}
        <Link href="/settings" className="set" aria-current={current(path === "/settings")}>
          <Icon name="settings" /><span>Settings</span>
        </Link>
      </nav>
      <main ref={main} tabIndex={-1}>{children}</main>
    </div>
  );
}
