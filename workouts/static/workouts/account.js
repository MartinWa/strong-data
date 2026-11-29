(function () {
  var toggle = document.querySelector("[data-account-toggle]");
  var panel = document.getElementById("account-menu");
  if (!toggle || !panel) return;

  var supported =
    typeof panel.showPopover === "function" && toggle.hasAttribute("popovertarget");
  if (supported) return;

  panel.hidden = true;
  toggle.setAttribute("data-disclosure", "");
  toggle.setAttribute("aria-expanded", "false");

  function setOpen(open) {
    panel.hidden = !open;
    toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }

  toggle.addEventListener("click", function () {
    setOpen(panel.hidden);
  });

  document.addEventListener("keydown", function (event) {
    if (event.key !== "Escape" || panel.hidden) return;
    setOpen(false);
    toggle.focus();
  });

  document.addEventListener("click", function (event) {
    if (panel.hidden) return;
    if (panel.contains(event.target) || toggle.contains(event.target)) return;
    setOpen(false);
  });
})();
