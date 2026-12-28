import { Component, type ReactNode } from "react";

/** A page that breaks leaves the menu alone, so there is always a way on. */
export class Broken extends Component<{ children: ReactNode }, { broken: boolean }> {
  state = { broken: false };
  static getDerivedStateFromError() {
    return { broken: true };
  }
  render() {
    if (!this.state.broken) return this.props.children;
    return (
      <div className="page">
        <h1 className="t1" tabIndex={-1}>This page stopped working</h1>
        <p>Your runs and questions are still saved. Load the page again, or choose another one.</p>
        <div><button type="button" className="btn b-brand" onClick={() => window.location.reload()}>Load it again</button></div>
      </div>
    );
  }
}
