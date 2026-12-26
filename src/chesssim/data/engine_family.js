"use strict";
/* Which family of engines plays: homologated or the new calibration. */
window.ChessSimEngineFamily = {
  mount(id, changed) {
    const box = document.getElementById(id);
    const buttons = [...box.querySelectorAll("button")];
    const names = {qualified:"Homologados", calibrated:"Nova calibração"};
    let value = "qualified", chosen = false;
    function draw() {
      for (const button of buttons) {
        const selected = button.dataset.family === value;
        button.classList.toggle("selected", selected);
        button.setAttribute("aria-pressed", String(selected));
      }
    }
    for (const button of buttons) {
      button.addEventListener("click", () => {
        chosen = true;
        value = button.dataset.family;
        draw();
        changed();
      });
    }
    draw();
    return {
      get value() { return value; },
      plays: player => player?.[value] === true,
      installed: player => value === "calibrated" ?
        player?.calibrated_installed === true : player?.installed === true,
      /* True when the family changed because the engines became available. */
      update(arena) {
        const ready = {qualified:arena.qualified_ready === true,
                       calibrated:arena.calibrated_ready === true};
        for (const button of buttons) {
          const family = button.dataset.family;
          const total = arena.players.filter(p => p[family] === true).length;
          button.textContent = names[family] + " · " + total;
          button.disabled = !ready[family] && family === "calibrated";
          button.title = button.disabled ? "Ainda não instalada neste computador" : "";
        }
        const before = value;
        if (!chosen && ready.calibrated) value = "calibrated";
        draw();
        return before !== value;
      },
    };
  },
};
