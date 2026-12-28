import { createRoot } from "react-dom/client";
import "@fontsource-variable/outfit";
import "@fontsource-variable/onest";
import "@fontsource-variable/jetbrains-mono";
import "./index.css"; // first: it evens out the browsers' own styles, such as Firefox's focus ring
import "./styles/components.css";
import App from "./App";

createRoot(document.getElementById("root")!).render(<App />);
