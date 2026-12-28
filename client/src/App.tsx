import { useEffect } from "react";
import { QueryClientProvider } from "@tanstack/react-query";
import { ThemeProvider } from "next-themes";
import { Redirect, Route, Switch, useLocation, useSearch } from "wouter";
import { AppLayout } from "@/components/layout/AppLayout";
import { Broken } from "@/components/pick/Broken";
import { queryClient } from "@/lib/queryClient";
import Arena from "@/pages/Arena";
import ArenaLeaderboard from "@/pages/ArenaLeaderboard";
import Compare from "@/pages/Compare";
import Datasets from "@/pages/Datasets";
import Learn from "@/pages/Learn";
import Home from "@/pages/Home";
import Models from "@/pages/Models";
import NewRun from "@/pages/NewRun";
import NotFound from "@/pages/not-found";
import Runs from "@/pages/Runs";
import Settings from "@/pages/Settings";
import Verdict from "@/pages/Verdict";

const TITLES: Record<string, string> = {
  "/": "Home", "/new": "New run", "/runs": "Runs", "/compare": "Side by side", "/models": "Models", "/datasets": "Datasets",
  "/settings": "Settings", "/arena": "Blind vote", "/arena/leaderboard": "Ranking", "/guide": "Guide",
};

/** Addresses from version 1, so old bookmarks still work. */
function Moved({ to }: { to: string }) {
  const search = useSearch();
  return <Redirect to={search ? `${to}?${search}` : to} replace />;
}

function Pages() {
  const [path] = useLocation();
  useEffect(() => {
    const name = TITLES[path] ?? (path.startsWith("/settings/") ? TITLES["/settings"] : undefined);
    document.title = name ? `${name} · EvalBench` : "EvalBench";
  }, [path]);

  return (
    <AppLayout>
      <Broken key={path}>
      <Switch>
        <Route path="/" component={Home} />
        <Route path="/new" component={NewRun} />
        <Route path="/runs" component={Runs} />
        <Route path="/runs/:id" component={Verdict} />
        <Route path="/compare" component={Compare} />
        <Route path="/models/:id?" component={Models} />
        <Route path="/datasets/:id?" component={Datasets} />
        <Route path="/settings/:part?" component={Settings} />
        <Route path="/arena" component={Arena} />
        <Route path="/arena/leaderboard" component={ArenaLeaderboard} />
        <Route path="/guide" component={Learn} />

        <Route path="/evaluate"><Moved to="/new" /></Route>
        <Route path="/evaluate/:id">{({ id }) => <Moved to={`/runs/${id}`} />}</Route>
        <Route path="/history"><Moved to="/runs" /></Route>
        <Route path="/learn"><Moved to="/guide" /></Route>
        <Route path="/leaderboard"><Moved to="/arena/leaderboard" /></Route>
        <Route component={NotFound} />
      </Switch>
      </Broken>
    </AppLayout>
  );
}

export default function App() {
  return (
    <ThemeProvider attribute={["class", "data-theme"]} defaultTheme="system" disableTransitionOnChange>
      <QueryClientProvider client={queryClient}>
        <Pages />
      </QueryClientProvider>
    </ThemeProvider>
  );
}
