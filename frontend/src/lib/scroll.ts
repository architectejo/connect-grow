/** Centre l'onglet actif dans une rangée défilante (à passer comme `ref` d'un lien). */
export function centerWhenActive(el: HTMLElement | null) {
  if (el?.getAttribute("aria-current") === "page" && typeof el.scrollIntoView === "function") {
    el.scrollIntoView({ inline: "center", block: "nearest" });
  }
}
