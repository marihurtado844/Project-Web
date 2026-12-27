// The navigation bar, shared by every page. It asks the API who is signed in, once, and
// shows Log in and Register to visitors, or My searches and Log out to signed-in users.

import { api, whileBusy } from "./api.js";

/** The signed-in user, or null for a visitor. A 401 is the normal answer for visitors. */
async function loadUser() {
  try {
    return await api("/api/auth/me");
  } catch (error) {
    if (error.status === 401) return null;
    throw error;
  }
}

/** Resolves to the user or null. Rejects only when the server cannot say (network, 500). */
export const currentUser = loadUser();

/** Sends a visitor to the login page, which brings them back here afterwards. */
export function goToLogin() {
  const here = window.location.pathname + window.location.search;
  window.location.replace(`/login?next=${encodeURIComponent(here)}`);
}

// Tell assistive tech which link is the page being shown.
for (const link of document.querySelectorAll(".site-nav a")) {
  if (link.pathname === window.location.pathname) link.setAttribute("aria-current", "page");
}

const signedOut = document.querySelector("#nav-signed-out");
const signedIn = document.querySelector("#nav-signed-in");
const logout = document.querySelector("#logout");

currentUser
  .then((user) => {
    if (user) {
      document.querySelector("#user-email").textContent = user.email;
      signedIn.hidden = false;
    } else {
      signedOut.hidden = false;
    }
  })
  // The page reports the error itself; the links still give a way to log in.
  .catch(() => {
    signedOut.hidden = false;
  });

logout.addEventListener("click", () => {
  whileBusy(logout, "Logging out…", async () => {
    try {
      await api("/api/auth/logout", { method: "POST" });
      window.location.assign("/login?logged_out");
    } catch (error) {
      // Every page has one live region for messages; the first one is the page's own.
      const alert = document.querySelector(".alert[aria-live]");
      alert.className = "alert error";
      alert.textContent = error.message;
    }
  });
});
