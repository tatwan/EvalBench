import { useEffect, useRef, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation } from "wouter";
import { Icon } from "@/components/pick/Icon";
import { useCompanies } from "@/hooks/use-library";
import { isAlive } from "@/lib/api";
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

/** Every page needs the server. When it is away, this says so instead of leaving the page to wait, and reads everything again when it is back. */
function ServerAway() {
  const client = useQueryClient();
  const { isError } = useQuery({ queryKey: ["alive"], queryFn: isAlive, staleTime: 0, refetchInterval: (query) => (query.state.status === "error" ? 3000 : 15_000) });
  const was = useRef(isError);
  useEffect(() => {
    if (was.current && !isError) {
      const others = { predicate: (query: { queryKey: readonly unknown[] }) => query.queryKey[0] !== "alive" };
      // What was asked of the server that hung will never be answered, so it is dropped before asking again.
      client.cancelQueries(others).then(() => client.invalidateQueries(others));
    }
    was.current = isError;
  }, [isError, client]);
  if (!isError) return null;
  return (
    <div className="alert away" role="alert">
      <span>
        <b>EvalBench’s server does not answer, so this page has nothing to show.</b> Your runs are still saved. Look at the terminal where you started EvalBench. Stop it with Control and C, then start it again with <code className="mono">npm run dev</code>. If it says that the address is in use, an earlier EvalBench is still open in another terminal: stop that one first. This page goes on by itself.
      </span>
    </div>
  );
}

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
      <main ref={main} tabIndex={-1}><ServerAway />{children}</main>
    </div>
  );
}
