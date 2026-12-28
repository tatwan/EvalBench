import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "wouter";
import { Icon } from "@/components/pick/Icon";
import { useCompanies } from "@/hooks/use-library";
import { needsYou } from "@/lib/providers";

const under = (...starts: string[]) => (path: string) => starts.some((start) => path === start || path.startsWith(`${start}/`));

/** Every place there is, in small groups. The first needs no name. */
const GROUPS = [
  { name: "", places: [{ href: "/", label: "Home", at: (path: string) => path === "/" }, { href: "/runs", label: "Runs", at: under("/runs") }] },
  { name: "Compare", places: [{ href: "/compare", label: "Side by side", at: under("/compare") }, { href: "/arena", label: "Blind vote", at: under("/arena") }] },
  { name: "Yours", places: [{ href: "/models", label: "Models", at: under("/models") }, { href: "/datasets", label: "Datasets", at: under("/datasets") }] },
  { name: "Help", places: [{ href: "/guide", label: "Guide", at: under("/guide") }, { href: "/settings", label: "Settings", at: under("/settings") }] },
];

const current = (yes: boolean) => (yes ? "page" as const : undefined);

export function AppLayout({ children }: { children: ReactNode }) {
  const [path] = useLocation();
  const main = useRef<HTMLElement>(null);
  const before = useRef(path), button = useRef<HTMLButtonElement>(null);
  const [isOpen, setOpen] = useState(false); // only narrow windows have a menu to open
  const needsLook = useCompanies().data?.some((c) => c.hasKey && needsYou(c.state));

  // A new page starts at its top, and the keyboard starts there too. The first page leaves the focus alone.
  useEffect(() => {
    if (before.current === path) return;
    before.current = path;
    setOpen(false);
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
      <nav className={`rail${isOpen ? " shown" : ""}`} aria-label="Main" onKeyDown={(e) => { if (e.key === "Escape" && isOpen) { setOpen(false); button.current?.focus(); } }}>
        <div className="brand"><Icon name="pulse" /><span>EvalBench</span></div>
        <Link href="/new" className="new" aria-current={current(path === "/new")}>New run</Link>
        <button ref={button} type="button" className="btn b-line menubtn" aria-expanded={isOpen} aria-controls="places" onClick={() => setOpen(!isOpen)}>{isOpen ? "Close" : "Menu"}{needsLook && !isOpen && <span className="flag"><span className="sr">, a key needs you</span></span>}</button>
        <div className="places" id="places">
          {GROUPS.map(({ name, places }) => (
            <div key={name} className="group-of" role={name ? "group" : undefined} aria-label={name || undefined}>
              {name && <p className="gl" aria-hidden="true">{name}</p>}
              {places.map(({ href, label, at }) => (
                <Link key={href} href={href} aria-current={current(at(path))} onClick={() => { if (isOpen && href === path) button.current?.focus(); setOpen(false); }}>
                  {label}{href === "/settings" && needsLook && <span className="flag"><span className="sr">, a key needs you</span></span>}
                </Link>
              ))}
            </div>
          ))}
        </div>
      </nav>
      <main ref={main} tabIndex={-1}>{children}</main>
    </div>
  );
}
