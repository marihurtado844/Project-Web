// The home page is public. The search form (issue #40) will live here.
import { currentUser } from "./nav.js";

currentUser.catch((error) => {
  const alert = document.querySelector("#page-alert");
  alert.className = "alert error";
  alert.textContent = error.message;
});
