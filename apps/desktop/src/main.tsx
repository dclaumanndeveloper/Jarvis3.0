import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { FloatingOrb } from "./FloatingOrb";
import { isOrbHash } from "./orbWindow";
import "./styles.css";
import "./hologram.css";
import "./theme.css";
import "./assistant.css";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    {isOrbHash(window.location.hash) ? <FloatingOrb /> : <App />}
  </StrictMode>
);
