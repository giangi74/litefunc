/**
 * The theme chosen in this browser, for the console and for the guide; without a choice it is that of the system.
 * Not a module, and loaded in the head: the page must not appear for a moment with the other colours.
 */
function applyTheme() {
  document.documentElement.style.colorScheme = localStorage.getItem("litefunc-theme") ?? ""; // "light", "dark" or nothing
}

applyTheme();
window.addEventListener("storage", applyTheme); // chosen in another tab
