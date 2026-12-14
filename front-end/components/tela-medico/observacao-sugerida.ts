import type { Analise, RegraDisparada, SituacaoAso } from "./tipos"

/**
 * Texto pré-preenchido da Observação do médico (14/12/2026): a frase da conduta que ele escolheu, do artifact
 * "Conduta ASO por Empresa" da Saúde, mais o que as regras disparadas no caso dizem: o motivo, para onde
 * encaminhar e a orientação (observação do cadastro da empresa ou providência do Protocolo BR MED). Modelo fixo,
 * sem LLM. O médico edita à vontade; a Justificativa obrigatória nunca vem preenchida (ver a tela).
 */

const FRASE: Record<SituacaoAso, string> = {
  LIBERADO: "Apto. Os achados não impedem a liberação.",
  LIBERADO_COM_ENCAMINHAMENTO: "Apto, com encaminhamento a especialista.",
  RETIDO: "ASO retido (pendência) até o retorno do encaminhamento.",
  INAPTO: "Inapto.",
}
const FRASE_LIBERADO_COM_PROVIDENCIAS = "Apto, com as providências abaixo."

/** Até quantas especialidades entram em "Encaminhamento" (a regra do laboratório indica uma por analito). */
const MAX_ESPECIALIDADES = 3

/**
 * Frases da orientação que ficam no cadastro e não vão para o ASO: nota para quem cadastra ("Ex.: ...",
 * "Basta a sistólica..."), pergunta, nome de pessoa e a própria conduta ("Apto, com encaminhamento..."), que
 * repetiria ou contradiria a escolha do médico na primeira linha.
 */
const FORA_DA_OBSERVACAO = [
  /^ex\.?\s*:/,
  /^basta /,
  /regra posterior ao documento/,
  /crit[ée]rio atualizado/,
  /^informe /,
  /\bdra?\./,
  /^descrever na anamnese/,
  /^cautela\.?$/,
  /^(apto|inapto|pendente)\b/,
]

/** A orientação em frases, sem as que ficam no cadastro. Corta só depois de palavra de 3+ letras: "Dr." não encerra. */
export function frasesDaOrientacao(texto: string): string[] {
  return texto
    .trim()
    .split(/(?<=[\p{L}\p{N}]{3}\.)\s+/u)
    .map((f) => f.trim())
    .filter((f) => f && !FORA_DA_OBSERVACAO.some((re) => re.test(f.toLowerCase())))
    .map((f) => (f.endsWith(".") ? f : `${f}.`))
}

/** Nome legível de cada parâmetro (`triglic` → "Triglicerídeos"), da normalidade da tela ou do `lido` da regra. */
function nomesDosParametros(analise: Analise, regra: RegraDisparada): Map<string, string> {
  const nomes = new Map<string, string>()
  for (const exame of analise.normalidade ?? []) {
    for (const p of exame.parametros ?? []) if (p.chave && p.nome) nomes.set(p.chave, p.nome)
  }
  // "Colesterol total 233 mg/dL (referência até 190); Gama GT 100 U/L (...)": um trecho por chave, na mesma ordem.
  const trechos = (regra.lido ?? "").split(";").map((t) => t.trim())
  const chaves = regra.chaves ?? []
  if (trechos.length === chaves.length) {
    chaves.forEach((chave, i) => {
      const nome = trechos[i].split(/\s\d/)[0].trim()
      if (!nomes.has(chave) && nome && !/^\d/.test(nome)) nomes.set(chave, nome)
    })
  }
  return nomes
}

/**
 * O motivo da regra para a observação. O do laboratório no protocolo vem por analito ("colesterol: Alterado sem
 * correlação clínica. ggt: Alterado sem correlação clínica.") e é agrupado pelo motivo, com o nome legível; o resto
 * ("NR-33/35: inferior a 20/40 e J3.") fica como está.
 */
function motivoDaRegra(regra: RegraDisparada, analise: Analise): string {
  const motivo = regra.motivo.trim()
  if (regra.origem !== "protocolo_brmed") return motivo
  const chaves = new Set(regra.chaves ?? [])
  const trechos = [...motivo.matchAll(/(\w+):\s*([^:]+?\.)(?=\s+\w+:|\s*$)/g)].map((m) => [m[1], m[2].trim()])
  if (!trechos.length || !trechos.every(([chave]) => chaves.has(chave))) return motivo
  const nomes = nomesDosParametros(analise, regra)
  const grupos = new Map<string, string[]>()
  for (const [chave, porque] of trechos) {
    const nome = nomes.get(chave) ?? chave.charAt(0).toUpperCase() + chave.slice(1)
    grupos.set(porque, [...(grupos.get(porque) ?? []), nome])
  }
  return [...grupos]
    .map(([porque, ns]) => `${ns.join(", ")}: ${porque.charAt(0).toLowerCase()}${porque.slice(1)}`)
    .join(" ")
}

function listar(itens: string[]): string {
  return itens.length > 1 ? `${itens.slice(0, -1).join(", ")} e ${itens[itens.length - 1]}` : (itens[0] ?? "")
}

/** O texto da Observação para a conduta `situacao`. `nomeExame` é o da tela ("HIPERTENSÃO ARTERIAL" → "Hipertensão arterial"). */
export function observacaoSugerida(
  situacao: SituacaoAso,
  analise: Analise,
  nomeExame: (nome: string) => string,
): string {
  const regras = analise.regras_disparadas ?? []

  const orientacoes: string[] = []
  for (const regra of regras) {
    for (const texto of regra.orientacoes ?? []) {
      for (const frase of frasesDaOrientacao(texto)) {
        // "Notificar." depois de "Notificar qualquer alteração." não acrescenta nada.
        if (!orientacoes.some((o) => o === frase || o.startsWith(frase.slice(0, -1)))) orientacoes.push(frase)
      }
    }
  }

  // Liberado não lista achados: se a regra pede alguma providência, ela vem logo abaixo.
  if (situacao === "LIBERADO") {
    return orientacoes.length
      ? [FRASE_LIBERADO_COM_PROVIDENCIAS, "", `Orientações: ${orientacoes.join(" ")}`].join("\n")
      : FRASE.LIBERADO
  }

  const linhas = [FRASE[situacao]]
  if (regras.length) {
    linhas.push("", "Achados:", ...regras.map((r) => `- ${nomeExame(r.exame)}: ${motivoDaRegra(r, analise)}`))
  }
  // Para onde encaminhar: as especialidades que a regra indica, primeiro as que o modelo também apontou.
  const especialidades = (analise.especialidades_sugeridas ?? [])
    .filter((e) => e.pela_regra)
    .sort((a, b) => (b.prob_modelo ?? 0) - (a.prob_modelo ?? 0))
    .slice(0, MAX_ESPECIALIDADES)
    .map((e) => e.nome)
  if (especialidades.length) linhas.push("", `Encaminhamento: ${listar(especialidades)}.`)
  if (orientacoes.length) linhas.push("", `Orientações: ${orientacoes.join(" ")}`)
  return linhas.join("\n")
}
