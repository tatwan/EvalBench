import { Link } from "wouter";

export default function NotFound() {
  return (
    <div className="page">
      <h1 className="t1" tabIndex={-1}>There is no such page.</h1>
      <p>The address may be old or mistyped. <Link className="link" href="/">Go to Home</Link></p>
    </div>
  );
}
