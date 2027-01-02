import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import RouteMap from "./RouteMap.jsx";

// Mounts only where a page has the placeholder, so other pages are not affected.
const container = document.getElementById("route-map");
if (container) {
  createRoot(container).render(
    <StrictMode>
      <RouteMap />
    </StrictMode>,
  );
}
