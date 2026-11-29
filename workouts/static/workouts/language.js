(function () {
  const select = document.querySelector("[data-language-select]");
  if (!select || !select.form) return;

  const form = select.form;
  if (typeof form.requestSubmit !== "function") return;

  const submit = form.querySelector('button[type="submit"]');
  const note = form.querySelector("[data-language-note]");
  if (submit) submit.hidden = true;
  if (note) note.hidden = false;

  select.addEventListener("change", function () {
    form.requestSubmit();
  });
})();
