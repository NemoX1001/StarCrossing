"use strict";
document.documentElement.classList.add("interactive");
document.querySelectorAll("[data-group]").forEach(group => {
  const buttons = group.querySelectorAll("button");
  buttons.forEach(button => button.addEventListener("click", () => {
    buttons.forEach(b => {
      b.setAttribute("aria-pressed", b === button ? "true" : "false");
      document.getElementById(b.dataset.tab).hidden = b !== button;
    });
  }));
});
const range = document.getElementById("range");
if (range) {
  const update = () => document.querySelectorAll("[data-move]").forEach(el => {
    el.hidden = range.value !== el.dataset.move;
  });
  range.addEventListener("input", update);
  update();
}
document.getElementById("print").addEventListener("click", () => window.print());
