/** A área com rolagem vertical mais próxima que contém o elemento. */
function areaDeRolagem(el: Element): HTMLElement | null {
  for (let pai = el.parentElement; pai; pai = pai.parentElement) {
    const { overflowY } = getComputedStyle(pai)
    if ((overflowY === "auto" || overflowY === "scroll") && pai.scrollHeight > pai.clientHeight) return pai
  }
  return null
}

/**
 * Leva o elemento ao meio da área com rolagem, logo depois de o PDF saltar.
 *
 * Quem chama é a lista que acompanha o visualizador, que salta para o mesmo
 * trecho no mesmo render. Medido no Chrome com janela (no headless tudo
 * passava, porque lá as animações terminam na hora):
 * - `scrollIntoView`, mesmo sem animação, interrompe as outras rolagens suaves
 *   da página: o PDF parava no meio do caminho em 2 de 5 vezes;
 * - a rolagem suave da lista não sai do lugar enquanto o pdf.js desenha as
 *   páginas do salto, e esperar quadros (`requestAnimationFrame`) chega a
 *   levar mais de 1 s — quem aperta "próximo" antes disso perdia a rolagem.
 * Por isso muda o `scrollTop` da área direto, sem animação, numa microtarefa:
 * depois dos efeitos do mesmo render, quando o PDF já saltou.
 */
export function centralizarDepoisDoPdf(alvo: () => Element | null | undefined): void {
  queueMicrotask(() => {
    const el = alvo()
    const area = el && areaDeRolagem(el)
    if (!el || !area) return
    const a = el.getBoundingClientRect()
    const b = area.getBoundingClientRect()
    area.scrollTop += (a.top + a.bottom) / 2 - (b.top + b.bottom) / 2
  })
}
