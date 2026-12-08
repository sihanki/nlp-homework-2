const slides = [...document.querySelectorAll(".slide")];
const previous = document.querySelector("#prev");
const next = document.querySelector("#next");
const count = document.querySelector("#slide-count");
let index = 0;
function showSlide(moveFocus = false) {
  const fromHash = Number(location.hash.slice(1));
  index =
    Number.isInteger(fromHash) && fromHash > 0 && fromHash <= slides.length
      ? fromHash - 1
      : 0;
  slides.forEach((slide, i) => {
    slide.hidden = i !== index;
  });
  previous.disabled = index === 0;
  next.disabled = index === slides.length - 1;
  count.textContent = `${String(index + 1).padStart(2, "0")} / ${String(slides.length).padStart(2, "0")}`;
  if (moveFocus) {
    slides[index].focus({ preventScroll: true });
    window.scrollTo(0, 0);
  }
}
function step(delta) {
  const i = index + delta;
  if (i >= 0 && i < slides.length) location.hash = String(i + 1);
}
previous.onclick = () => step(-1);
next.onclick = () => step(1);
window.addEventListener("hashchange", () => showSlide(true));
document.addEventListener("keydown", (e) => {
  if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
  if (["ArrowLeft", "ArrowRight", "PageUp", "PageDown"].includes(e.key)) {
    e.preventDefault();
    step(["ArrowLeft", "PageUp"].includes(e.key) ? -1 : 1);
  }
});
document.querySelector(".deck-controls").hidden = false;
showSlide();
