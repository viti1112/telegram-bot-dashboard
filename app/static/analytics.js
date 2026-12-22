(() => {
  let autoRefresh = true;
  document.addEventListener("change", (event) => {
    if (event.target && event.target.id === "auto-refresh") {
      autoRefresh = event.target.checked;
      // Otherwise the focused checkbox would keep blocking refreshes.
      event.target.blur();
    }
  });
  setInterval(async () => {
    if (!autoRefresh || document.hidden) return;
    try {
      const response = await fetch(window.location.href);
      if (response.redirected) {
        window.location.href = response.url;
        return;
      }
      if (!response.ok) return;
      const doc = new DOMParser().parseFromString(await response.text(), "text/html");
      const next = doc.querySelector("main.content");
      const current = document.querySelector("main.content");
      const focused = document.activeElement;
      if (!next || !current) return;
      if (focused && (focused.tagName === "SELECT" || focused.tagName === "INPUT")) return;
      const toggle = next.querySelector("#auto-refresh");
      if (toggle) toggle.checked = autoRefresh;
      current.replaceWith(next);
    } catch (error) {
      console.warn("Auto-refresh failed", error);
    }
  }, 60000);
})();
