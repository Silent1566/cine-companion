import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { EmbedAvatarPage, isEmbedAvatarPath } from "./pages/EmbedAvatarPage";
import "./styles.css";

const root = document.getElementById("root");
if (!root) throw new Error("Missing application root");
const embedEntry = isEmbedAvatarPath(window.location.pathname);
if (embedEntry) {
  const bg = new URLSearchParams(window.location.search).get("bg") === "dark" ? "dark" : "transparent";
  document.documentElement.dataset.cineEmbedBg = bg;
}
createRoot(root).render(<StrictMode>{embedEntry ? <EmbedAvatarPage /> : <App />}</StrictMode>);
