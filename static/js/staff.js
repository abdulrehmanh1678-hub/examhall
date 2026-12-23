// Small conveniences on teacher pages. Everything still works without them.

for (const form of document.querySelectorAll("form[data-confirm]")) {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
}

for (const button of document.querySelectorAll("[data-print]")) {
  button.addEventListener("click", () => window.print());
}

// Question form: show only what belongs to the chosen kind.
const kinds = document.querySelectorAll('input[name="kind"]');
if (kinds.length) {
  const update = () => {
    const kind = document.querySelector('input[name="kind"]:checked')?.value;
    for (const part of document.querySelectorAll("[data-kinds]")) {
      part.hidden = !part.dataset.kinds.split(" ").includes(kind);
    }
  };
  kinds.forEach((input) => input.addEventListener("change", update));
  update();
}

// "Choose all" for a bank on the pick page.
for (const all of document.querySelectorAll("[data-check-all]")) {
  all.addEventListener("change", () => {
    for (const box of all.closest("section").querySelectorAll('input[name="question"]')) box.checked = all.checked;
  });
}

// While an exam is running, keep the class list up to date.
const roster = document.getElementById("roster");
if (roster?.dataset.url) {
  const refresh = async () => {
    if (document.hidden) return;
    try {
      const response = await fetch(roster.dataset.url, { credentials: "same-origin", redirect: "error" });
      if (!response.ok) throw new Error();
      roster.innerHTML = await response.text();
      roster.classList.remove("is-old");
    } catch {
      roster.classList.add("is-old");
    }
  };
  setInterval(refresh, 8000);
}
