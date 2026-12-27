// Signed-in users only: visitors go to the login page and come back here afterwards.
import { currentUser, goToLogin } from "./nav.js";

try {
  if (await currentUser) {
    document.querySelector("#content").hidden = false;
  } else {
    goToLogin();
  }
} catch (error) {
  const alert = document.querySelector("#page-alert");
  alert.className = "alert error";
  alert.textContent = error.message;
}
