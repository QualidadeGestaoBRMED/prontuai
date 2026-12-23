"use client"

import * as DialogPrimitive from "@radix-ui/react-dialog"
import { Fragment, useEffect, useMemo, useRef, useState, type ReactNode } from "react"
import { foraDaFaixa, type NivelNormalidade } from "@/components/exames-comparativo-table"
import { cn } from "@/lib/utils"
import { CheckIcon, LinkIcon, Loader2 } from "lucide-react"
import { useCopiarLink } from "@/components/botao-copiar-link"
import { VisualizadorPdf, type ControleNavegacao, type Destaque } from "@/components/visualizador-pdf"
import type { ParametroLido } from "@/types/normalidade"
import { rotuloTipoExame } from "./documento-medico"
import { DetalhesModelo } from "./detalhes-modelo"
import { observacaoSugerida } from "./observacao-sugerida"
import type {
  AlteracaoLaudo,
  CampoFicha,
  Analise,
  DecisaoMedico,
  ExamePrevisto,
  MotivoSemSugestao,
  NormalidadeExame,
  ReferenciaCliente,
  RegraDisparada,
  RegrasManuaisExame,
  SituacaoAso,
  TipoExame,
} from "./tipos"
import "./tela-medico.css"

/**
 * Revisão do ASO pelo médico. Reprodução fiel do protótipo
 * `tela-medico-prontuai-v4.html`, sobre o contrato do doc da API de
 * Normalidade e Conduta Sugerida. É o conteúdo do modal aberto pela lista de
 * `/medico` (ver `modal-revisao-aso.tsx`). Enquanto a API não existe, recebe a
 * análise montada do documento aprovado (`documento-medico.ts`), mostra o PDF
 * de verdade no lugar da página simulada do protótipo e registra a decisão só
 * na tela.
 */

// Rótulos para a tela
export const CONDUTA: Record<SituacaoAso, string> = {
  LIBERADO: "Liberado",
  LIBERADO_COM_ENCAMINHAMENTO: "Liberado com encaminhamento",
  RETIDO: "Retido",
  INAPTO: "Inapto",
}
export const TIPO_EXAME: Record<TipoExame, string> = {
  ADMISSIONAL: "Admissional",
  PERIODICO: "Periódico",
  RETORNO_AO_TRABALHO: "Retorno ao trabalho",
  MUDANCA_DE_RISCO: "Mudança de risco",
  DEMISSIONAL: "Demissional",
}
const ATIVIDADE: Record<string, string> = {
  NR_35: "NR-35 · trabalho em altura",
  NR_33: "NR-33 · espaço confinado",
  NR_10: "NR-10 · eletricidade",
}
const CAMPO_FICHA: Record<string, string> = {
  doencas_cronicas_diabetes_mellitus: "Diabetes",
  doencas_cronicas_diabetes_mellitus_uso_medicamento: "Usa medicamento",
  doencas_cronicas_hipertensao: "Hipertensão",
}
const VALOR_FICHA: Record<string, string> = { sim: "Sim", nao: "Não", nao_informado: "não informado" }
const SEM_SUGESTAO: Record<MotivoSemSugestao, string> = {
  CONFIANCA_BAIXA: "A confiança ficou abaixo do limite. Decida a partir dos dados.",
  FORA_DO_PROTOCOLO: "Caso fora do protocolo. Decida a partir dos dados.",
  FALHA_NA_LEITURA: "Não foi possível ler a ficha médica ou buscar os dados do pedido.",
  PEDIDO_DIVERGENTE: "O pedido informado não bate com o documento. Confira a identificação antes de decidir.",
  APTO_COM_RESTRICAO: "O médico examinador registrou apto com restrições. Confira o documento antes de decidir.",
}
// A exigência como ação ("Reter o ASO"), não como situação: é o que o médico precisa fazer.
const ACAO_EXIGIDA: Record<string, string> = { reter_aso: "Reter o ASO", inapto: "Inapto" }

// Palavras curtas que não são sigla: "TESTE ERGOMÉTRICO E ELETROCARDIOGRAMA", "RADIOGRAFIA DE COLUNA".
const CONECTIVOS = new Set(["A", "AO", "AS", "O", "OS", "E", "DE", "DA", "DO", "DAS", "DOS", "EM", "NA", "NO", "COM", "POR"])

/** "TRIGLICERÍDEOS" → "Triglicerídeos"; siglas curtas ("AP/PERFIL", "ECG", "PSA") ficam como vêm. */
function nomeExame(nome: string): string {
  const baixo = nome
    .split(/(\s+|\/)/)
    .map((p) => (/^[A-ZÀ-Ý0-9-]{1,3}$/.test(p) && !CONECTIVOS.has(p) ? p : p.toLowerCase()))
    .join("")
  return baixo.charAt(0).toUpperCase() + baixo.slice(1)
}

/** O que cada ação de regra vira na etiqueta, e o tom dela. */
const ACAO_CHIP: Record<string, { texto: string; tom: "bad" | "sec" | "neutro" | "warn" }> = {
  inapto: { texto: "Inapto", tom: "bad" },
  reter_aso: { texto: "Reter ASO", tom: "bad" },
  encaminhar: { texto: "Encaminhar", tom: "sec" },
  comunicado: { texto: "Comunicar empresa", tom: "neutro" },
  avaliar_individualmente: { texto: "Avaliar individualmente", tom: "warn" },
}

/**
 * A regra que disparou em uma linha (simplificação de 09/12/2026): o critério e, em etiquetas, o que ela pede. É o
 * único lugar da tela em que a regra aparece; a coluna da decisão só resume encaminhamento e comunicado.
 */
function LinhaRegra({ criterio, acoes }: { criterio: string; acoes: string[] }) {
  return (
    <div className="regra-linha">
      {criterio && <span className="crit">{normalizarTexto(criterio)}</span>}
      {criterio && acoes.length > 0 && <Icone nome="arrow" />}
      {acoes.map((a) => (
        <span key={a} className={`chip ${ACAO_CHIP[a]?.tom ?? "neutro"}`}>{ACAO_CHIP[a]?.texto ?? a}</span>
      ))}
    </div>
  )
}

/** Linha recolhida no fim da revisão: ícone, título, um resumo do conteúdo e a seta. */
function Recolhido({ icone, tom, titulo, resumo, children }: {
  icone: NomeIcone
  tom: "ok" | "bad" | "warn" | "neutro"
  titulo: string
  resumo?: ReactNode
  children: ReactNode
}) {
  return (
    <details className="recolhido">
      <summary>
        <span className={`mini ${tom}`}><Icone nome={icone} /></span>
        <b>{titulo}</b>
        {resumo && <span className="resumo">{resumo}</span>}
        <Icone nome="chev" />
      </summary>
      <div className="recolhido-corpo">{children}</div>
    </details>
  )
}

/** Sem acento e maiúsculo, para ligar a regra manual ("AUDIOMETRIA TONAL") ao exame do pedido. */
function semAcento(texto: string): string {
  return texto.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toUpperCase().trim()
}

// Enquanto a API de conduta não existe, toda análise cai aqui.
const SUGESTAO_INDISPONIVEL =
  "A sugestão de conduta do ProntuAI ainda não está disponível. Decida a partir dos exames e do documento."

/** "Glicose 192 mg/dL", com o valor como saiu no laudo. */
function valorParametro(p: ParametroLido): string {
  const valor = p.valor_texto ?? (p.valor != null ? String(p.valor) : "")
  return `${p.nome} ${valor}${p.unidade && valor ? " " + p.unidade : ""}`.trim()
}

// Palavras curtas que vêm em caixa alta nas planilhas das empresas ("ACIMA DE 350") e não são sigla.
const MINUSCULAS = new Set([
  "A", "O", "E", "AS", "OS", "DE", "DA", "DO", "DAS", "DOS", "EM", "NO", "NA", "NOS", "NAS", "AO", "AOS", "OU",
  "COM", "SEM", "POR", "PARA", "QUE", "ATE", "ATÉ", "MAIS", "MENOS",
])
// Siglas com cinco letras ou mais que ficam como estão.
const SIGLAS = new Set(["MODEC", "HBA1C"])

/**
 * Texto de regra e de laudo no padrão da tela: sem caixa alta gritada ("ACIMA DE 350 mg/dL" → "Acima de 350 mg/dL",
 * siglas curtas como ECG e PSA ficam) e com maiúscula no início e depois de dois-pontos ("achado: alteração da
 * repolarização" → "Achado: Alteração da repolarização").
 */
function normalizarTexto(texto: string | null | undefined): string {
  if (!texto) return ""
  return texto
    .trim()
    .replace(/[\p{Lu}\d]*\p{Lu}[\p{Lu}\d]*/gu, (w: string, pos: number, todo: string) =>
      // Letra colada em barra ou hífen é categoria ("C/D/E", "A-B"), não palavra: fica. Maiúscula no começo de palavra
      // em caixa mista ("Eosinófilos") também fica: não é o "E" conectivo.
      /\d/.test(w) || SIGLAS.has(w) || /[/-]/.test(todo[pos - 1] ?? "") || /[/-]/.test(todo[pos + w.length] ?? "") ||
      /\p{L}/u.test(todo[pos - 1] ?? "") || /\p{Ll}/u.test(todo[pos + w.length] ?? "")
        ? w
        : w.length >= 5 || MINUSCULAS.has(w)
          ? w.toLowerCase()
          : w,
    )
    .replace(/(^|[:.!?]\s+)(\p{Ll})/gu, (_, antes: string, letra: string) => antes + letra.toUpperCase())
}

/**
 * O critério da regra repete o que foi lido no laudo ("Achado: Alteração da repolarização" e "Alteração inespecífica
 * da repolarização ventricular"): as palavras do achado estão todas no critério. Aí só o achado aparece.
 */
function criterioRepete(lido: string | null | undefined, criterio: string): boolean {
  const palavras = (t: string) =>
    semAcento(t).replace(/^ACHADO:\s*/, "").split(/[^A-Z0-9]+/).filter((w) => w.length >= 4)
  const doLido = palavras(lido ?? "")
  const doCriterio = new Set(palavras(criterio))
  return doLido.length > 0 && doLido.every((w) => doCriterio.has(w))
}

/** O valor sem o nome do parâmetro quando ele repete o do exame ("Creatinina" → "1,32 mg/dL"). */
function valorNoExame(p: ParametroLido, exame: string): string {
  const nome = semAcento(p.nome)
  const doExame = semAcento(exame)
  if (nome && (doExame === nome || doExame.startsWith(nome + " ") || nome.startsWith(doExame + " "))) {
    const valor = p.valor_texto ?? (p.valor != null ? String(p.valor) : "")
    if (valor) return `${valor}${p.unidade ? " " + p.unidade : ""}`
  }
  return valorParametro(p)
}

// Quanto os Pontos de atenção esperam a conduta antes de mostrar a leitura do laudo com aviso.
const ESPERA_DA_CONDUTA_MS = 8000

// Nos exames normais, quantos valores aparecem antes do "+N".
const VALORES_NORMAIS = 3

/**
 * A regra da empresa para o parâmetro, ao lado da faixa do laudo ("Regra Modec: ACIMA DE 350 mg/dL"): a faixa do
 * laboratório diz se o valor é normal; a da empresa, o que ela exige. Disparou: a ação vem junto, em destaque.
 */
function RegraDoCliente({ empresa, regra, comDirecao = false }: {
  empresa: string
  regra: ReferenciaCliente
  /** O valor já aparece com "acima/abaixo" e a referência: "Acima do valor de referência" só repetiria. */
  comDirecao?: boolean
}) {
  if (regra.disparou) {
    const criterio = regra.referencia || regra.alteracao
    const generico = comDirecao && /^(acima|abaixo) d[oa] (valor|faixa) de refer/i.test(criterio.trim())
    return <LinhaRegra criterio={generico ? "" : criterio} acoes={regra.acoes} />
  }
  return <div className="cli">Regra {empresa}: {normalizarTexto(regra.referencia || regra.alteracao)}</div>
}

// Exames: o que pede atenção primeiro, normais recolhidos
type TipoItem = "alterado" | "faltante" | "inconclusivo" | "normal"
const SEVERIDADE: Record<TipoItem, number> = { alterado: 0, faltante: 1, inconclusivo: 2, normal: 3 }
interface Item {
  p: ExamePrevisto
  n: NormalidadeExame | undefined
  tipo: TipoItem
  /** Exame de laudo alterado (audiometria, ECG, RX...). */
  laudo?: AlteracaoLaudo
  /** Regras da empresa que dispararam sobre o que não é exame da lista (PA, IMC, peso, doença da ficha). */
  regras?: RegraDisparada[]
  /** Regras manuais da empresa sobre este exame: o médico confere no laudo. */
  manuais?: RegrasManuaisExame[]
}

type NomeIcone = "check" | "x" | "up" | "down" | "help" | "alert" | "file" | "chev" | "spark" | "arrow" | "user"

function Icone({ nome }: { nome: NomeIcone }) {
  return (
    <svg className="i" aria-hidden="true">
      <use href={`#i-${nome}`} />
    </svg>
  )
}

function SpriteIcones() {
  return (
    <svg width="0" height="0" style={{ position: "absolute" }} aria-hidden="true">
      <symbol id="i-check" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5" /></symbol>
      <symbol id="i-x" viewBox="0 0 24 24"><path d="M18 6 6 18M6 6l12 12" /></symbol>
      <symbol id="i-up" viewBox="0 0 24 24"><path d="M12 19V5M5 12l7-7 7 7" /></symbol>
      <symbol id="i-down" viewBox="0 0 24 24"><path d="M12 5v14M19 12l-7 7-7-7" /></symbol>
      <symbol id="i-help" viewBox="0 0 24 24"><path d="M9.1 9a3 3 0 0 1 5.8 1c0 2-3 3-3 3M12 17h.01" /></symbol>
      <symbol id="i-alert" viewBox="0 0 24 24">
        <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3" />
        <path d="M12 9v4M12 17h.01" />
      </symbol>
      <symbol id="i-file" viewBox="0 0 24 24">
        <path d="M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7Z" />
        <path d="M14 2v4a2 2 0 0 0 2 2h4" />
      </symbol>
      <symbol id="i-chev" viewBox="0 0 24 24"><path d="m9 18 6-6-6-6" /></symbol>
      <symbol id="i-arrow" viewBox="0 0 24 24"><path d="M5 12h14M13 6l6 6-6 6" /></symbol>
      <symbol id="i-user" viewBox="0 0 24 24">
        <path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2" />
        <circle cx="12" cy="7" r="4" />
      </symbol>
      <symbol id="i-spark" viewBox="0 0 24 24"><path d="M12 2l2.4 7.2L22 12l-7.6 2.8L12 22l-2.4-7.2L2 12l7.6-2.8Z" /></symbol>
    </svg>
  )
}

const agoraIso = () => new Date().toISOString().replace(/\.\d{3}Z$/, "Z")

/** O PDF do documento. `blob` null: não foi possível baixar (arquivado ou fora do ar). */
export interface PdfDocumento {
  blob: Blob | null
  url: string | null
  carregarTexto: () => Promise<import("@/types/localizacao").LinhaTexto[] | null>
}

interface TelaMedicoProps {
  analise: Analise
  /** Nome do paciente, em destaque no cabeçalho (fora do doc da API). */
  paciente?: string | null
  /** null enquanto o PDF baixa. */
  pdf: PdfDocumento | null
  /** O X do cabeçalho e o clique fora do cartão: voltam para a lista. */
  onFechar: () => void
  /** Conduta já registrada nesta análise, para reabrir com o selo "Registrado". */
  decisaoRegistrada?: SituacaoAso | null
  /**
   * A sugestão ainda está sendo calculada (a fila da aprovação não terminou): a tela abre com os exames e o bloco
   * da sugestão espera à parte. Registrar fica para depois, porque a decisão aponta para o que o médico viu e a
   * regra pode exigir uma conduta.
   */
  condutaCarregando?: boolean
  /** A sugestão não veio (rota ou modelo fora do ar): os exames ficam com a referência do laudo e um aviso. */
  condutaFalhou?: boolean
  /** Auditor (STC-1374) num documento sem cálculo guardado: a abertura dele não chama o modelo. */
  condutaNaoCalculada?: boolean
  /** "3 de 12": o documento na lista, quando a revisão tem setas para o anterior e o próximo. */
  posicaoNaLista?: string
  /** Grava a decisão; `false` (ou erro) mantém a tela sem o selo "Registrado" e avisa. */
  onRegistrar?: (decisao: DecisaoMedico) => Promise<boolean> | boolean | void
  /** Auditor (STC-1374): vê a sugestão e a ficha, mas não registra a decisão. */
  somenteLeitura?: boolean
  /** Avisa quando o documento abre ou fecha: a tela alarga, e as setas de fora acompanham a borda. */
  onDocumentoAberto?: (aberto: boolean) => void
}

/** O formato dos Pontos de atenção enquanto a conduta chega: título, três exames e a lista recolhida. */
function EsqueletoPontos() {
  return (
    <div className="esqueleto" role="status" aria-label="Carregando os pontos de atenção">
      <div className="grupo">
        <span className="osso osso-titulo" />
        <ul className="issues">
          {[0, 1, 2].map((k) => (
            <li key={k} className="issue">
              <span className="osso osso-ico" />
              <span className="osso-linhas">
                <span className="osso osso-nome" />
                <span className="osso osso-valor" />
              </span>
            </li>
          ))}
        </ul>
      </div>
      <div className="recolhidos">
        {[0, 1].map((k) => <span key={k} className="osso osso-recolhido" />)}
      </div>
    </div>
  )
}

export function TelaMedico({
  analise,
  paciente,
  pdf,
  onFechar,
  decisaoRegistrada = null,
  condutaCarregando = false,
  condutaFalhou = false,
  condutaNaoCalculada = false,
  posicaoNaLista,
  onRegistrar,
  onDocumentoAberto,
  somenteLeitura = false,
}: TelaMedicoProps) {
  const ctx = analise.contexto
  const sug = analise.conduta_sugerida
  const exames = analise.presenca_exames.exames
  // Regra automática da empresa para o parâmetro (a manual, `disparou` null, não decide): quando existe, é ela que diz
  // se o valor está alterado, não a faixa do laudo (decisão de 09/12/2026).
  const refsCliente = analise.referencias_cliente
  const regrasDaEmpresa = (chave: string) =>
    (refsCliente?.regras ?? []).filter((r) => r.chaves.includes(chave) && r.disparou !== null)
  const pelaEmpresa = (par: ParametroLido): boolean | null => {
    const regras = regrasDaEmpresa(par.chave)
    return regras.length ? regras.some((r) => r.disparou) : null
  }
  const alterado = (par: ParametroLido) => pelaEmpresa(par) ?? foraDaFaixa(par)
  const normById: Record<string, NormalidadeExame> = Object.fromEntries(
    analise.normalidade.map((n) => [
      n.exame_id,
      n.parametros ? { ...n, classificacao: n.parametros.some(alterado) ? "alterado" : "normal" } : n,
    ]),
  )
  // Exame de laudo alterado (a tela só olhava laboratório: audiometria com perda severa aparecia "sem alteração").
  const laudo = analise.alteracoes_laudo ?? []
  const itens: Item[] = exames.map((p) => {
    const n = normById[p.exame_id]
    const l = p.encontrado ? laudo.find((a) => a.nomes.includes(p.exame)) : undefined
    const tipo: TipoItem = !p.encontrado ? "faltante" : l ? "alterado" : n ? n.classificacao : "normal"
    return { p, n, tipo, laudo: l }
  })
  const semLinha = (id: string, exame: string): ExamePrevisto => ({ exame_id: id, exame, encontrado: true, pagina: null })
  laudo
    .filter((a) => !itens.some((i) => i.laudo === a))
    .forEach((a) => itens.push({ p: semLinha(`laudo-${a.chave}`, a.exame), n: undefined, tipo: "alterado", laudo: a }))
  // Regra da empresa que disparou e não lê nenhum exame mostrado (PA, IMC, peso, doença da ficha): entra à parte.
  const chavesMostradas = new Set([
    ...analise.normalidade.flatMap((n) => (n.parametros ?? []).map((par) => par.chave)),
    ...laudo.map((a) => a.chave),
  ])
  const soltas = (analise.regras_disparadas ?? []).filter((d) => !(d.chaves ?? []).some((c) => chavesMostradas.has(c)))
  Array.from(new Set(soltas.map((d) => d.exame))).forEach((exame) =>
    itens.push({
      p: semLinha(`regra-${exame}`, nomeExame(exame)),
      n: undefined,
      tipo: "alterado",
      regras: soltas.filter((d) => d.exame === exame),
    }),
  )
  itens.sort((a, b) => SEVERIDADE[a.tipo] - SEVERIDADE[b.tipo])
  // Regras manuais do caso (o ProntuAI não avalia sozinho) vão para a linha do próprio exame, em "Conferir no laudo".
  // A regra sem avaliação automática só entra ali quando o exame dela está no documento: o back manda todas as da
  // empresa em todo documento (a Modec tem 21) e o resto fica recolhido.
  const mesmoExame = (a: string, b: string) => {
    const x = semAcento(a)
    const y = semAcento(b)
    return x === y || (Math.min(x.length, y.length) >= 5 && (x.includes(y) || y.includes(x)))
  }
  const manuaisSoltas: RegrasManuaisExame[] = []
  const outrasRegrasCliente: RegrasManuaisExame[] = []
  for (const g of analise.regras_manuais_do_caso ?? []) {
    const item = itens.find(
      (i) => i.tipo !== "faltante" && [i.p.exame, ...(i.laudo?.nomes ?? [])].some((nome) => mesmoExame(nome, g.exame)),
    )
    if (item) item.manuais = [...(item.manuais ?? []), g]
    else if (g.avaliavel) manuaisSoltas.push(g)
    else outrasRegrasCliente.push(g)
  }
  const disparadasNo = (chave: string) =>
    (analise.regras_disparadas ?? []).filter((d) => (d.chaves ?? []).includes(chave))
  // Regra do Protocolo BR MED sobre valor de laboratório (glicemia, HbA1c, hemograma): vai na linha do parâmetro.
  // A da empresa já chega lá por referencias_cliente.
  const doProtocolo = (chave: string) => disparadasNo(chave).filter((d) => d.origem !== "empresa")
  const temRegra = (i: Item) =>
    !!i.regras?.length ||
    (i.tipo === "alterado" && (i.n?.parametros ?? []).some((par) => doProtocolo(par.chave).length > 0)) ||
    (!!i.laudo && disparadasNo(i.laudo.chave).length > 0) ||
    (i.tipo === "alterado" && (i.n?.parametros ?? []).some((par) => pelaEmpresa(par) === true))
  // Simplificação de 09/12/2026: o que aciona regra, o que o médico confere no laudo, as outras alterações; o resto
  // (normais, faltantes, regras sem exame no documento, ficha) fica recolhido no fim. Faltante segue fora dos pontos de
  // atenção (09/12/2026) e continua pendência no aviso antes de liberar.
  const atencao = itens.filter((i) => i.tipo === "alterado" || i.tipo === "inconclusivo")
  const acionam = atencao.filter(temRegra)
  // Todas as regras que dispararam pedem o mesmo (o caso comum: reter, encaminhar, comunicar): diz uma vez no
  // título do grupo, também com um exame só; com ações diferentes, cada exame mostra as dele (padrão de 10/12/2026).
  const acoesDisparadas = [
    ...(analise.regras_disparadas ?? []).map((d) => d.acoes),
    ...(refsCliente?.regras ?? []).filter((r) => r.disparou).map((r) => r.acoes),
  ]
  const conjuntosDeAcoes = new Set(acoesDisparadas.map((a) => [...a].sort().join("|")))
  // Na ordem da regra (reter antes de encaminhar), não na alfabética.
  const acoesDoGrupo =
    acionam.length > 0 && acoesDisparadas.length > 0 && acoesDisparadas[0].length && conjuntosDeAcoes.size === 1
      ? acoesDisparadas[0]
      : null
  const conferir = itens.filter((i) => i.tipo !== "faltante" && !temRegra(i) && !!i.manuais?.length)
  const outrasAlteracoes = atencao.filter((i) => !temRegra(i) && !i.manuais?.length)
  const naoEncontrados = itens.filter((i) => i.tipo === "faltante")
  const normais = itens.filter((i) => i.tipo === "normal" && !i.manuais?.length)
  const pendentes = naoEncontrados.length + atencao.filter((i) => i.tipo === "inconclusivo").length
  const totalConferir = conferir.length + manuaisSoltas.length

  // Documento, recolhido por padrão
  const [docAberto, setDocAberto] = useState(false)
  // Os Pontos de atenção esperam a conduta: a referência da empresa e as regras que dispararam chegam com ela e
  // reorganizam a coluna. Passado o tempo, mostram a leitura do laudo com aviso, para o médico não ficar sem os exames.
  const [esperaLonga, setEsperaLonga] = useState(false)
  useEffect(() => {
    setEsperaLonga(false)
    if (!condutaCarregando) return
    const t = window.setTimeout(() => setEsperaLonga(true), ESPERA_DA_CONDUTA_MS)
    return () => window.clearTimeout(t)
  }, [condutaCarregando])
  const pontosEmEspera = condutaCarregando && !esperaLonga
  useEffect(() => {
    onDocumentoAberto?.(docAberto)
  }, [docAberto, onDocumentoAberto])
  // O exame da última ida pela "Pág. N". `chave` muda a cada clique, para o
  // visualizador rolar e marcar de novo.
  const [destaque, setDestaque] = useState<(Destaque & { exame: string; indice: number }) | null>(null)
  const [fixAbertos, setFixAbertos] = useState<Record<string, boolean>>({})
  // Exame de laboratório recolhido (11/12/2026, mesma regra da Checagem): fechado, só a etiqueta Alterado/Normal; o
  // 1º clique no exame mostra os valores alterados, o 2º, todos. Exame sem valor alterado vai direto a todos.
  const [niveis, setNiveis] = useState<Record<string, NivelNormalidade>>({})
  const nivelDe = (id: string): NivelNormalidade => niveis[id] ?? "fechada"
  const mudarNivel = (id: string, nivel: NivelNormalidade) =>
    setNiveis((atual) => (atual[id] === nivel ? atual : { ...atual, [id]: nivel }))
  const [correcoes, setCorrecoes] = useState<Record<string, string>>({})
  const [escolha, setEscolha] = useState<SituacaoAso | null>(null)
  const [obs, setObs] = useState("")
  // Observação pré-preenchida (14/12/2026): segue a conduta escolhida até o médico mexer no campo; depois, é dele.
  // Nunca preenche a Justificativa (conduta diferente da exigida pela regra): o texto pronto anularia a exigência.
  const [obsEditada, setObsEditada] = useState(false)
  const exigida = analise.acao_obrigatoria?.situacao_aso ?? null
  const obsPronta = useMemo(
    () => (escolha && (!exigida || escolha === exigida) ? observacaoSugerida(escolha, analise, nomeExame) : ""),
    [escolha, exigida, analise],
  )
  useEffect(() => {
    if (!obsEditada) setObs(obsPronta)
  }, [obsPronta, obsEditada])
  const [registrado, setRegistrado] = useState<SituacaoAso | null>(decisaoRegistrada)
  // A decisão já gravada chega junto com a sugestão, depois de a tela abrir.
  useEffect(() => {
    if (decisaoRegistrada) setRegistrado((atual) => atual ?? decisaoRegistrada)
  }, [decisaoRegistrada])
  const [enviando, setEnviando] = useState(false)
  // A hora da decisão só anda quando o médico mexe em algo, como no protótipo.
  const [decididoEm, setDecididoEm] = useState("")
  const [toastMsg, setToastMsg] = useState<{ texto: string; ok: boolean; visivel: boolean }>({
    texto: "",
    ok: false,
    visivel: false,
  })

  const docRef = useRef<HTMLDivElement>(null)
  // O link que abre esta revisão direto (`/medico?viewId=`).
  const { copiado: linkCopiado, copiar: copiarLink } = useCopiarLink(analise.analise_id)
  const docToggleRef = useRef<HTMLButtonElement>(null)
  const docHideRef = useRef<HTMLButtonElement>(null)
  const focoRef = useRef<string | null>(null)
  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)

  useEffect(() => {
    setDecididoEm(agoraIso())
    return () => {
      if (toastTimerRef.current) clearTimeout(toastTimerRef.current)
    }
  }, [])

  // Foco depois da troca de tela (botões que somem e o select que aparece).
  useEffect(() => {
    const alvo = focoRef.current
    if (!alvo) return
    focoRef.current = null
    if (alvo === "doc-hide") docHideRef.current?.focus()
    else if (alvo === "doc-toggle") docToggleRef.current?.focus()
    else document.getElementById(alvo)?.focus()
  })

  // Em tela estreita (abaixo de 1100 px, como notebook com zoom de 125%) as
  // colunas empilham e o documento abre abaixo da lista de exames, fora da
  // vista: o "Pág. N" parecia não fazer nada. Traz o painel para a tela; em
  // tela larga ele já está visível e nada rola.
  useEffect(() => {
    if (docAberto) docRef.current?.scrollIntoView({ block: "nearest", behavior: "smooth" })
  }, [docAberto, destaque?.chave])

  // Vai à ocorrência `indice` do exame (dá a volta nas pontas), como na Checagem.
  const mostrarOcorrencia = (p: ExamePrevisto, indice: number) => {
    const ocorrencias = p.ocorrencias ?? []
    if (!ocorrencias.length) return
    const i = (indice + ocorrencias.length) % ocorrencias.length
    setDestaque((d) => ({ ...ocorrencias[i], exame: p.exame_id, indice: i, chave: (d?.chave ?? 0) + 1 }))
    setDocAberto(true)
  }
  // "Pág. N": o primeiro valor alterado; clicar de novo no mesmo exame passa
  // para o próximo alterado. Exame sem alteração vai sempre ao mesmo lugar.
  const irPara = (p: ExamePrevisto) =>
    mostrarOcorrencia(p, p.ocorrencias_alteradas && destaque?.exame === p.exame_id ? destaque.indice + 1 : 0)

  const mostrarToast = (texto: string, ok: boolean) => {
    setToastMsg({ texto, ok, visivel: true })
    if (toastTimerRef.current) clearTimeout(toastTimerRef.current)
    toastTimerRef.current = setTimeout(() => setToastMsg((t) => ({ ...t, visivel: false })), 2400)
  }

  const buildPayload = (): DecisaoMedico => {
    const exibida = !!sug
    return {
      sugestao_exibida: exibida,
      concordou_com_sugestao: sug && escolha ? escolha === sug.situacao_aso : null,
      conduta_final: { situacao_aso: escolha, observacao: obs.trim() || null },
      normalidade_final: Object.entries(correcoes).map(([exame_id, classificacao]) => ({ exame_id, classificacao })),
      decidido_em: decididoEm,
    }
  }

  // As regras da empresa por parâmetro do laudo; cada regra aparece uma vez por exame (a do hemograma inteiro não
  // se repete em cada parâmetro).
  const regrasDoParametro = (chave: string, mostradas: Set<string>, soDisparadas = false, comDirecao = false): ReactNode[] =>
    (refsCliente?.regras ?? [])
      .filter((r) => r.chaves.includes(chave) && !mostradas.has(r.regra_id) && (!soDisparadas || r.disparou))
      .map((r) => {
        mostradas.add(r.regra_id)
        return <RegraDoCliente key={r.regra_id} empresa={refsCliente!.empresa} regra={r} comDirecao={comDirecao} />
      })

  // Um parâmetro do exame de laboratório: o valor, a seta de quem vai para o outro lado, a referência (a da empresa,
  // se ela tem limite próprio, senão a do laudo) e as regras dele.
  const linhaParametro = (par: ParametroLido, n: NormalidadeExame, exame: string, mostradas: Set<string>) => {
        // A empresa tem limite próprio ("ACIMA DE 350 mg/dL"): ele é a referência que decide e substitui a do laudo.
        // Sem limite próprio (a regra usa a faixa do laudo, como a creatinina da Modec), fica a do laudo.
        const daEmpresa = regrasDaEmpresa(par.chave)
        const comLimite = daEmpresa.find((r) => r.disparou && r.referencia) ?? daEmpresa.find((r) => r.referencia)
        if (comLimite) mostradas.add(comLimite.regra_id)
        return (
          <div key={par.chave}>
            {/* Corrigido pelo revisor na Checagem: a dica diz o que o OCR tinha lido (sem etiqueta ao lado do valor). */}
            <span className="val" title={par.valor_lido ? `Corrigido na Checagem · lido no laudo: ${par.valor_lido}` : undefined}>
              {valorNoExame(par, exame)}
            </span>{" "}
            {/* A seta do exame já diz acima/abaixo. Só o parâmetro que vai para o outro lado (hemograma com um valor
                acima e outro abaixo) leva a própria seta; sem direção, fica a palavra "alterado". */}
            {!alterado(par) ? null : par.situacao !== "acima" && par.situacao !== "abaixo" ? (
              <span className="dir">alterado</span>
            ) : par.situacao !== (n.direcao === "abaixo" ? "abaixo" : "acima") ? (
              <span className="dir-ico" aria-label={par.situacao}><Icone nome={par.situacao === "abaixo" ? "down" : "up"} /></span>
            ) : (
              <span className="sr-only">{par.situacao}</span>
            )}
            {comLimite ? (
              <span className="ref"> · ref. {normalizarTexto(comLimite.referencia).replace(/^./, (c) => c.toLowerCase())}</span>
            ) : par.referencia ? (
              <span className="ref"> · ref. {par.referencia}</span>
            ) : null}
            {comLimite?.disparou && <LinhaRegra criterio="" acoes={comLimite.acoes} />}
            {alterado(par)
              ? regrasDoParametro(par.chave, mostradas, false, true)
              : regrasDoParametro(par.chave, mostradas, !(pelaEmpresa(par) === false && foraDaFaixa(par)))}
            {doProtocolo(par.chave)
              .filter((d) => !mostradas.has(d.regra_id))
              .map((d) => {
                mostradas.add(d.regra_id)
                return <LinhaRegra key={d.regra_id} criterio={normalizarTexto(d.motivo)} acoes={d.acoes} />
              })}
          </div>
        )
  }
  // Lido no laudo: o que tem valor para mostrar.
  const lido = (par: ParametroLido) => par.valor_texto != null || par.valor != null

  const renderItem = (item: Item) => {
    const { p, n, tipo, laudo: l, regras, manuais } = item
    // Os avisos de divergência ("o laudo conclui normal") vêm do laudo, da regra e da regra manual: um só por texto.
    const avisos = new Set<string>()
    let ico: ReactNode
    let detail: ReactNode
    const mostradas = new Set<string>()
    // Exame de laboratório com valor lido: abre em níveis pelo clique (ver `niveis`).
    const comValores = !l && !regras && tipo !== "faltante" && !!n?.parametros?.some(lido)
    const nivel = comValores ? nivelDe(p.exame_id) : "todos"
    if (l) {
      // Exame de laudo: o que foi lido e as regras da empresa que dispararam sobre ele.
      ico = <span className="ico bad"><Icone nome="alert" /></span>
      detail = (
        <>
          <span className="val">{normalizarTexto(l.texto)}</span>
          {disparadasNo(l.chave).map((d) => (
            <LinhaRegra key={d.regra_id} criterio={criterioRepete(l.texto, d.motivo) ? "" : d.motivo} acoes={d.acoes} />
          ))}
        </>
      )
      ;[l.aviso, ...disparadasNo(l.chave).map((d) => d.aviso)].forEach((a) => a && avisos.add(a))
    } else if (regras) {
      ico = <span className="ico bad"><Icone nome="alert" /></span>
      detail = regras.map((d) => (
        <div key={d.regra_id}>
          {d.lido && <span className="val">{normalizarTexto(d.lido)}</span>}
          <LinhaRegra criterio={criterioRepete(d.lido, d.motivo) ? "" : d.motivo} acoes={d.acoes} />
        </div>
      ))
      regras.forEach((d) => d.aviso && avisos.add(d.aviso))
    } else if (tipo === "faltante") {
      ico = <span className="ico bad"><Icone nome="x" /></span>
      detail = "Previsto no pedido, não encontrado no documento."
    } else if (comValores && n?.parametros) {
      ico = tipo === "alterado"
        ? <span className="ico bad"><Icone nome={n.direcao === "abaixo" ? "down" : "up"} /></span>
        : <span className="ico ok"><Icone nome="check" /></span>
      const lidos = n.parametros.filter(lido)
      const fora = lidos.filter(alterado)
      if (nivel === "fechada") {
        // As ações da regra que disparou ficam à vista com o exame fechado: "Reter ASO" não pode depender de um clique.
        // Quando o título do grupo já as diz, não repete.
        const acoes = acoesDoGrupo
          ? []
          : Array.from(new Set(lidos.flatMap((par) => [
              ...regrasDaEmpresa(par.chave).filter((r) => r.disparou).flatMap((r) => r.acoes),
              ...doProtocolo(par.chave).flatMap((d) => d.acoes),
            ])))
        detail = (
          <>
            <span className={fora.length ? "badge bad" : "badge ok"}>{fora.length ? "Alterado" : "Normal"}</span>
            <span className="dica-detalhar">Clique para detalhar</span>
            {acoes.length > 0 && <LinhaRegra criterio="" acoes={acoes} />}
          </>
        )
      } else {
        const mostrar = nivel === "alterados" && fora.length ? fora : [...fora, ...lidos.filter((par) => !alterado(par))]
        detail = (
          <>
            {mostrar.map((par) => linhaParametro(par, n, nomeExame(p.exame), mostradas))}
            <span className="niveis">
              {mostrar.length < lidos.length && (
                <button className="link" type="button" onClick={(e) => { e.stopPropagation(); mudarNivel(p.exame_id, "todos") }}>
                  Ver todos ({lidos.length})
                </button>
              )}
              <button className="link" type="button" onClick={(e) => { e.stopPropagation(); mudarNivel(p.exame_id, "fechada") }}>
                Recolher
              </button>
            </span>
          </>
        )
      }
    } else if (tipo === "alterado" && n) {
      const abaixo = n.direcao === "abaixo"
      ico = <span className="ico bad"><Icone nome={abaixo ? "down" : "up"} /></span>
      detail = (
        <>
          <span className="val">{n.valor}{n.unidade ? " " + n.unidade : ""}</span>
          <span className="sr-only">{abaixo ? " abaixo" : " acima"}</span>
          {n.faixa_referencia ? ` · ref. ${n.faixa_referencia.texto}` : ""}
        </>
      )
    } else if (tipo === "inconclusivo") {
      ico = <span className="ico warn"><Icone nome="help" /></span>
      detail = "Resultado não lido no laudo. Confira no documento."
    } else {
      ico = <span className="ico ok"><Icone nome="check" /></span>
      const lidos = n?.parametros?.filter((par) => par.valor_texto != null || par.valor != null) ?? []
      // No normal, a regra da empresa que disparou (o limite dela pode ser mais rígido) e, no valor fora da faixa do
      // laudo que a empresa aceita, a regra que o deixa normal.
      const disparadas = lidos.flatMap((par) =>
        regrasDoParametro(par.chave, mostradas, !(pelaEmpresa(par) === false && foraDaFaixa(par))),
      )
      detail = lidos.length
        ? <>
            <span className="val">
              {lidos.slice(0, VALORES_NORMAIS).map((par) => valorNoExame(par, nomeExame(p.exame))).join(" · ")}
              {lidos.length > VALORES_NORMAIS ? ` · +${lidos.length - VALORES_NORMAIS}` : ""}
            </span>
            {disparadas}
          </>
        : n?.parametros
          ? "Sem alteração"
          : !n && analise.contexto_disponivel === false
            ? "Encontrado no documento"
            : n && n.valor
        ? <span className="val">{n.valor}{n.unidade ? " " + n.unidade : ""}</span>
        : "Sem alteração"
    }

    let regrasManuais: ReactNode = null
    if (manuais?.length) {
      // O exame tem regra manual: o que foi lido nele e o que a regra pede, para conferir no laudo. Quando uma regra
      // automática já disparou no exame, ela decide; as manuais ficam sempre recolhidas.
      const lidoManual = manuais.map((g) => normalizarTexto(g.lido)).filter(Boolean).join(" · ")
      manuais.forEach((g) => g.aviso && avisos.add(g.aviso))
      if (tipo === "normal") {
        ico = <span className="ico warn"><Icone nome="help" /></span>
        detail = lidoManual ? <span className="val">{lidoManual}</span> : null
      }
      const textos = Array.from(new Set(manuais.flatMap((g) => g.regras.map(normalizarTexto))))
      // Regra do cliente nunca vem descrita: só a contagem, e o texto na expansão (pedido de 10/12/2026).
      regrasManuais = textos.length > 0 && (
        <details className="mais-regras">
          <summary>
            <Icone nome="chev" />
            {`${textos.length} ${textos.length > 1 ? "regras" : "regra"} do cliente para este exame`}
          </summary>
          <ul className="regras-manuais">{textos.map((r) => <li key={r}>{r}</li>)}</ul>
        </details>
      )
    }
    if (avisos.size || regrasManuais) {
      detail = (
        <>
          {detail}
          {Array.from(avisos).map((a) => <span key={a} className="aviso-laudo"><Icone nome="alert" />{normalizarTexto(a)}</span>)}
          {regrasManuais}
        </>
      )
    }

    const id = p.exame_id
    // O clique no exame: fechado → alterados (ou todos, sem alterado) → todos.
    const avancar = () =>
      mudarNivel(id, nivel === "fechada" && n?.parametros?.some((par) => lido(par) && alterado(par)) ? "alterados" : "todos")
    // O Auditor (STC-1374) não corrige leitura.
    const fix = n && !somenteLeitura ? (
      <div className="fix" id={`fix-${id}`}>
        {fixAbertos[id] ? (
          <>
            <label htmlFor={`sel-${id}`} style={{ color: "var(--muted-fg)" }}>Sua leitura:</label>
            <select
              id={`sel-${id}`}
              data-exame={id}
              className={correcoes[id] ? "changed" : undefined}
              value={correcoes[id] ?? ""}
              onChange={(e) => {
                const v = e.target.value
                setCorrecoes((c) => {
                  const nova = { ...c }
                  if (v) nova[id] = v
                  else delete nova[id]
                  return nova
                })
                setDecididoEm(agoraIso())
              }}
            >
              <option value="">Manter ({n.classificacao})</option>
              <option value="normal">Normal</option>
              <option value="alterado">Alterado</option>
            </select>
          </>
        ) : (
          <button
            className="link"
            type="button"
            onClick={() => {
              focoRef.current = `sel-${id}`
              setFixAbertos((f) => ({ ...f, [id]: true }))
            }}
          >
            Corrigir leitura
          </button>
        )}
      </div>
    ) : null

    // Como na Checagem (11/12/2026): o clique no exame leva o documento até ele (de novo, à próxima ocorrência) e
    // abre os valores. O "Pág. N" fica só como indicação de onde o exame está.
    const vaiAoDocumento = !!p.pagina && !!p.ocorrencias?.length
    const clicavel = comValores || vaiAoDocumento
    const abrirExame = () => {
      if (vaiAoDocumento) irPara(p)
      if (comValores) avancar()
    }
    const page = p.pagina ? (
      <span className="page-ind" title={`Página ${p.pagina} do documento`}>
        <Icone nome="file" />
        Pág. {p.pagina}
      </span>
    ) : null

    const ativo = docAberto && destaque?.exame === id
    // Faltante na Comparação com o laudo no documento: diz de onde veio a prova.
    const origem = p.encontrado_por ? (
      <div className="detail" style={{ fontSize: 12, color: "var(--muted-fg)" }}>
        {p.encontrado_por === "valor_lido"
          ? "Não identificado pelo nome na Comparação; encontrado pelo valor lido no laudo."
          : "Não identificado na Comparação; o revisor confirmou que o laudo está no documento."}
      </div>
    ) : null
    return (
      <li
        key={id}
        className={cn("issue", ativo && "active", clicavel && "abre")}
        data-pg={p.pagina || ""}
        onClick={clicavel ? (e) => {
          // Botões, seleção e expansões dentro do exame têm ação própria.
          if ((e.target as HTMLElement).closest("button, select, summary, a, label")) return
          abrirExame()
        } : undefined}
        tabIndex={clicavel ? 0 : undefined}
        aria-label={vaiAoDocumento ? `${nomeExame(p.exame)}: ver na página ${p.pagina} do documento` : undefined}
        onKeyDown={clicavel ? (e) => {
          if (e.target !== e.currentTarget || (e.key !== "Enter" && e.key !== " ")) return
          e.preventDefault()
          abrirExame()
        } : undefined}
      >
        {ico}
        <span className="name">{nomeExame(p.exame)}</span>
        {page}
        <div className="detail">{detail}</div>
        {origem}
        {fix}
      </li>
    )
  }

  // Trabalhador e ficha. Desde 09/12/2026 a conduta manda a ficha já em texto: sinais vitais e hábitos com o valor
  // ("120x80 mmHg", "ex-fumante") e, do resto, só o que está marcado ("Hipertensão": "sim"). A função e o tipo de
  // exame já estão no cabeçalho.
  const nomeCampo = (f: CampoFicha) => CAMPO_FICHA[f.campo] || f.campo
  const HABITOS = new Set(["Tabagismo", "Etilismo", "Atividade física"])
  const marcadosFicha = ctx.ficha_medica.filter((f) => f.valor === "sim" && !HABITOS.has(f.campo))
  const habitos = ctx.ficha_medica.filter((f) => HABITOS.has(f.campo))
  const sinaisVitais = ctx.ficha_medica.filter(
    (f) => f.valor !== "sim" && f.valor !== "nao" && f.valor !== "nao_informado" && !HABITOS.has(f.campo),
  )
  // Formato antigo (sim/não por campo, do protótipo): continua como antes.
  const fichaAntiga = ctx.ficha_medica.filter((f) => f.valor === "nao" || f.valor === "nao_informado")
  const pares = (campos: CampoFicha[]) =>
    campos.map((f) => (
      <span key={f.campo} className="pair">
        <span>{nomeCampo(f)}:</span>{" "}
        <b className={f.valor === "nao_informado" ? "na" : ""}>{VALOR_FICHA[f.valor] || f.valor}</b>
      </span>
    ))
  const kv: [string, ReactNode][] = [
    [
      "Atividade crítica",
      ctx.atividades_criticas.length
        ? ctx.atividades_criticas.map((a) => (
            <span key={a} className="badge bad"><Icone nome="alert" />{ATIVIDADE[a] || a}</span>
          ))
        : "Nenhuma",
    ],
    ["Riscos", ctx.riscos.length ? ctx.riscos.map((r) => r.charAt(0).toUpperCase() + r.slice(1)).join(", ") : "Nenhum"],
  ]
  if (sinaisVitais.length) kv.push(["Sinais vitais", pares(sinaisVitais)])
  if (habitos.length) kv.push(["Hábitos", pares(habitos)])
  // Ficha sem nenhum campo (nem PA, nem peso): não foi lida no documento, o que não é o mesmo que "nada marcado".
  const fichaNaoLida = ctx.ficha_medica.length === 0
  kv.push([
    fichaNaoLida ? "Ficha médica" : "Marcado na ficha",
    fichaNaoLida
      ? "Não lida no documento. Consulte o PDF."
      : marcadosFicha.length
        ? marcadosFicha.map((f) => <span key={f.campo} className="badge warn">{nomeCampo(f)}</span>)
        : "Nada marcado",
  ])
  if (fichaAntiga.length) kv.push(["Ficha médica", pares(fichaAntiga)])
  // A regra do cliente que disparou já está em "Acionam regra"; não se repete aqui.
  const valorFicha = (campo: string) => ctx.ficha_medica.find((f) => f.campo === campo)?.valor
  const resumoTrabalhador = [
    ctx.atividades_criticas.map((a) => ATIVIDADE[a] || a).join(", "),
    marcadosFicha.map(nomeCampo).join(", "),
    valorFicha("PA") && `PA ${valorFicha("PA")}`,
    valorFicha("IMC") && `IMC ${valorFicha("IMC")}`,
    ctx.riscos.length ? `${ctx.riscos.length} risco${ctx.riscos.length > 1 ? "s" : ""}` : "",
  ]
    .filter(Boolean)
    .join(" · ")

  // Documento
  const exameDestacado = destaque ? exames.find((p) => p.exame_id === destaque.exame) : undefined
  // Botão flutuante do visualizador, no visual do da Checagem, mas SÓ com os
  // alterados (decisão de 25/11): passa pelos exames com valor fora da faixa e
  // pelos valores alterados do exame aberto. Num exame sem alteração, aberto
  // pelo "Pág. N", o botão não aparece. A Checagem segue com todos.
  const navegacao: ControleNavegacao[] = []
  const sequencia = itens.filter((i) => i.tipo === "alterado" && i.p.ocorrencias?.length).map((i) => i.p)
  const posicao = destaque ? sequencia.findIndex((p) => p.exame_id === destaque.exame) : -1
  if (destaque && exameDestacado && posicao >= 0) {
    if (sequencia.length > 1) {
      const vizinho = (passo: number) => sequencia[(posicao + passo + sequencia.length) % sequencia.length]
      navegacao.push({
        rotulo: `exame ${posicao + 1} de ${sequencia.length}`,
        dica: exameDestacado.exame,
        rotuloAnterior: "Exame anterior",
        rotuloProximo: "Próximo exame",
        onAnterior: () => mostrarOcorrencia(vizinho(-1), 0),
        onProximo: () => mostrarOcorrencia(vizinho(1), 0),
      })
    }
    const total = exameDestacado.ocorrencias_alteradas ? exameDestacado.ocorrencias?.length ?? 0 : 0
    if (total > 1) {
      navegacao.push({
        rotulo: `ocorrência ${destaque.indice + 1} de ${total}`,
        rotuloAnterior: "Valor alterado anterior",
        rotuloProximo: "Próximo valor alterado",
        onAnterior: () => mostrarOcorrencia(exameDestacado, destaque.indice - 1),
        onProximo: () => mostrarOcorrencia(exameDestacado, destaque.indice + 1),
      })
    }
  }

  // Sugestão
  // A probabilidade de encaminhamento do modelo, não a confiança do lado sugerido: 0,06 aparece como 6%.
  const pct = sug ? Math.round((analise.prob_encaminhamento ?? sug.confianca) * 100) : 0
  const medidor = (
    <div className="conf">
      <span className="meter" role="img" aria-label={`Probabilidade de encaminhamento ${pct}%`}>
        <span style={{ width: `${pct}%` }} />
      </span>
      <span>
        Probabilidade de encaminhamento <b>{pct}%</b>
      </span>
    </div>
  )

  // Decisão
  const libera = escolha === "LIBERADO" || escolha === "LIBERADO_COM_ENCAMINHAMENTO"
  // Exigência de regra (contrato v3.1): outra conduta, inclusive mais rígida, só com justificativa.
  const exigencia = analise.acao_obrigatoria ?? null
  // Exigência do Protocolo BR MED (empresa sem regra própria) não é "do cliente": a dica fica neutra.
  const dicaExigencia = exigencia?.origem.some((id) => id.startsWith("empresa."))
    ? "Exigida pela regra do cliente. Outra conduta exige justificativa."
    : "Exigida pela regra. Outra conduta exige justificativa."
  // As regras aparecem só nos pontos de atenção; a coluna da decisão resume encaminhamento e comunicado.
  const disparadas = analise.regras_disparadas ?? []
  // Na sugestão, só as regras do cliente que não estão nos pontos de atenção (senão a mesma regra aparece duas vezes).
  const regrasCliente = (sug?.regras_cliente ?? []).filter((r) => !disparadas.some((d) => d.regra_id === r.exame_id))
  // A sugestão é a própria exigência da regra (como no artifact das regras por empresa): "Reter o ASO".
  const sugestaoExigida = !!exigencia && !!sug && sug.situacao_aso === exigencia.situacao_aso
  const comunicar = Array.from(new Set(disparadas.filter((d) => d.acoes.includes("comunicado")).map((d) => d.exame)))
  const especialidades = analise.especialidades_sugeridas ?? []
  // Encaminhamento e comunicado em duas linhas: é o que o médico precisa levar para a decisão.
  const resumoAcoes = (especialidades.length > 0 || comunicar.length > 0) && (
    <dl className="resumo-acoes">
      {especialidades.length > 0 && (
        <>
          <dt>Encaminhar para</dt>
          <dd>{especialidades.map((e) => e.nome.charAt(0).toUpperCase() + e.nome.slice(1)).join(", ")}</dd>
        </>
      )}
      {comunicar.length > 0 && (
        <>
          <dt>Comunicar à empresa</dt>
          <dd>{comunicar.map(nomeExame).join(", ")}</dd>
        </>
      )}
    </dl>
  )
  const pedeJustificativa = !!exigencia && !!escolha && escolha !== exigencia.situacao_aso
  const semJustificativa = pedeJustificativa && !obs.trim()
  const footHint = somenteLeitura
    ? "Somente leitura: seu cargo vê a conduta, mas não registra a decisão."
    : condutaCarregando
    ? "Aguarde a sugestão do ProntuAI para registrar."
    : !escolha
    ? "Escolha uma conduta para registrar."
    : semJustificativa
      ? "Escreva a justificativa para registrar uma conduta diferente da exigida."
      : exigencia
        ? escolha === exigencia.situacao_aso
          ? "Você está seguindo a conduta exigida pela regra."
          : "Você está registrando uma conduta diferente da exigida, com justificativa."
        : !sug
      ? "Decisão sem sugestão do ProntuAI."
      : escolha === sug.situacao_aso
        ? "Você está mantendo a conduta sugerida."
        : "Você está alterando a conduta sugerida."

  return (
    // O espaço em volta do cartão (a margem do `.shell` e a faixa fora dele, em
    // tela larga) faz o papel do fundo do modal: clicar nele fecha.
    <div
      className={posicaoNaLista ? "tm tm-modal com-setas" : "tm tm-modal"}
      onClick={(e) => {
        const alvo = e.target as HTMLElement
        if (alvo === e.currentTarget || alvo.classList.contains("shell")) onFechar()
      }}
    >
      <SpriteIcones />

      <div className={docAberto ? "shell doc-open" : "shell"}>
        <div className="modal">
          <header className="head">
            <div className="t">
              <div className="title-row">
                <DialogPrimitive.Title asChild>
                  <h1>Revisão do ASO</h1>
                </DialogPrimitive.Title>
                {posicaoNaLista && <span className="pos" aria-live="polite">{posicaoNaLista}</span>}
                {registrado ? (
                  <span className="badge ok"><Icone nome="check" />Registrado: {CONDUTA[registrado]}</span>
                ) : (
                  <span className="badge warn">Aguardando decisão</span>
                )}
              </div>
              <div className="ctx">
                {/* Empresa e função ainda não chegam ao ProntuAI: no lugar, o paciente. */}
                {[
                  paciente || ctx.empresa ? <b key="b">{paciente || ctx.empresa}</b> : null,
                  paciente && ctx.empresa ? ctx.empresa : null,
                  ctx.funcao,
                  ctx.tipo_exame ? TIPO_EXAME[ctx.tipo_exame as TipoExame] || rotuloTipoExame(ctx.tipo_exame) : null,
                  analise.pedido_exame_id ? `Pedido ${analise.pedido_exame_id}` : null,
                ]
                  .filter(Boolean)
                  .map((parte, i) => (
                    <Fragment key={i}>
                      {i > 0 && " · "}
                      {parte}
                    </Fragment>
                  ))}
              </div>
              {/* Escrita pelo revisor ao aprovar na Checagem, no "Deseja encaminhar para análise médica?". */}
              {analise.observacao_revisor && (
                <p className="obs-revisor">
                  <b>Observação do revisor:</b> {analise.observacao_revisor}
                </p>
              )}
            </div>
            <div className="tools">
              <button
                className="btn icon-btn"
                type="button"
                onClick={copiarLink}
                aria-label="Copiar link do documento"
                title={linkCopiado ? "Link copiado" : "Copiar link do documento"}
              >
                {linkCopiado ? <CheckIcon className="i" /> : <LinkIcon className="i" />}
              </button>
              <button
                ref={docToggleRef}
                className="btn doc-toggle"
                type="button"
                aria-controls="tm-doc"
                aria-expanded={docAberto}
                onClick={() => {
                  focoRef.current = "doc-hide"
                  setDocAberto(true)
                }}
              >
                <Icone nome="file" />
                <span>Ver documento</span>
              </button>
              <button
                className="x"
                type="button"
                aria-label="Fechar"
                onClick={onFechar}
              >
                <Icone nome="x" />
              </button>
            </div>
          </header>

          <div className="body">
            {/* Revisão */}
            <div className="review">
              <section aria-label="Pontos de atenção" aria-busy={pontosEmEspera}>
                {pontosEmEspera ? (
                  <EsqueletoPontos />
                ) : (
                <>
                {(condutaCarregando || condutaFalhou || condutaNaoCalculada) && (
                  <p className="aviso-regras" role="status">
                    <Icone nome="alert" />
                    {condutaCarregando
                      ? "As regras do cliente ainda estão sendo calculadas. Por enquanto, referências do laudo."
                      : condutaNaoCalculada
                        ? "As regras do cliente ainda não foram calculadas. Referências do laudo."
                        : "Regras do cliente indisponíveis. Referências do laudo."}
                  </p>
                )}
                {acionam.length > 0 && (
                  <div className={acoesDoGrupo ? "grupo acoes-no-titulo" : "grupo"}>
                    <h2 className="eyebrow">
                      Acionam regra <span className="badge bad">{acionam.length}</span>
                      {/* Protocolo BR MED é o padrão: só a regra de empresa ganha o nome no título. */}
                      {refsCliente?.empresa && <span className="eyebrow-sub">Regras de {refsCliente.empresa}</span>}
                    </h2>
                    {acoesDoGrupo && (
                      <div className="regra-linha acoes-grupo">
                        <span className="crit">{acionam.length > 1 ? `As ${acionam.length} pedem` : "Pede"}</span>
                        <Icone nome="arrow" />
                        {acoesDoGrupo.map((a) => (
                          <span key={a} className={`chip ${ACAO_CHIP[a]?.tom ?? "neutro"}`}>{ACAO_CHIP[a]?.texto ?? a}</span>
                        ))}
                      </div>
                    )}
                    <ul className="issues">{acionam.map(renderItem)}</ul>
                  </div>
                )}
                {totalConferir > 0 && (
                  // Expansivo e sempre fechado, qualquer que seja a quantidade de exames (10/12/2026). Fechado, o alerta
                  // lembra que a regra manual não foi avaliada pelo ProntuAI e precisa ser conferida antes de decidir.
                  <details className="grupo grupo-expansivo">
                    <summary>
                      <h2 className="eyebrow">
                        Conferir no laudo <span className="badge warn">{totalConferir}</span>
                        <span className="eyebrow-sub">Regra manual: o ProntuAI não decide sozinho</span>
                      </h2>
                      <span className="resumo alerta"><Icone nome="alert" />Confira antes de decidir</span>
                      <Icone nome="chev" />
                    </summary>
                    <ul className="issues">
                      {conferir.map(renderItem)}
                      {manuaisSoltas.map((g) =>
                        renderItem({
                          p: { exame_id: `manual-${g.exame}`, exame: nomeExame(g.exame), encontrado: true, pagina: null },
                          n: undefined,
                          tipo: "normal",
                          manuais: [g],
                        }),
                      )}
                    </ul>
                  </details>
                )}
                {outrasAlteracoes.length > 0 && (
                  // Expansível como o "Conferir no laudo" (10/12/2026): com outros grupos na tela, vem fechado com os
                  // nomes dos exames no resumo; sozinho ("Pontos de atenção"), vem aberto para não esconder o caso.
                  <details className="grupo grupo-expansivo" open={!(acionam.length || totalConferir)}>
                    <summary>
                      <h2 className="eyebrow">
                        {acionam.length || totalConferir ? "Outras alterações" : "Pontos de atenção"}{" "}
                        <span className="badge bad">{outrasAlteracoes.length}</span>
                      </h2>
                      <span className="resumo">
                        {outrasAlteracoes.map((i) => nomeExame(i.p.exame)).join(" · ")}
                      </span>
                      <Icone nome="chev" />
                    </summary>
                    <ul className="issues">{outrasAlteracoes.map(renderItem)}</ul>
                  </details>
                )}
                {!acionam.length && !totalConferir && !outrasAlteracoes.length && (
                  <div className="grupo">
                    <h2 className="eyebrow">Pontos de atenção</h2>
                    <ul className="issues">
                      <li className="issue">
                        <span className="ico ok"><Icone nome="check" /></span>
                        <span className="name">Nada fora do esperado</span>
                      </li>
                    </ul>
                  </div>
                )}

                <div className="recolhidos">
                  {normais.length > 0 && (
                    <Recolhido
                      icone="check"
                      tom="ok"
                      titulo={`${normais.length} exame${normais.length > 1 ? "s" : ""} sem alteração`}
                      resumo={normais.map((i) => nomeExame(i.p.exame)).join(" · ")}
                    >
                      <ul className="issues">{normais.map(renderItem)}</ul>
                    </Recolhido>
                  )}
                  {naoEncontrados.length > 0 && (
                    <Recolhido
                      icone="x"
                      tom="bad"
                      titulo={`${naoEncontrados.length} exame${naoEncontrados.length > 1 ? "s" : ""} não encontrado${
                        naoEncontrados.length > 1 ? "s" : ""
                      }`}
                      resumo={naoEncontrados.map((i) => nomeExame(i.p.exame)).join(" · ")}
                    >
                      <ul className="issues">{naoEncontrados.map(renderItem)}</ul>
                    </Recolhido>
                  )}
                  {outrasRegrasCliente.length > 0 && (
                    <Recolhido
                      icone="help"
                      tom="neutro"
                      titulo={`${outrasRegrasCliente.reduce((t, g) => t + g.regras.length, 0)} regras do cliente sem avaliação automática`}
                      resumo="exames fora deste documento"
                    >
                      <ul className="regras-outras">
                        {outrasRegrasCliente.map((g) => (
                          <li key={g.exame}>
                            <b>{nomeExame(g.exame)}</b>
                            <ul className="regras-manuais">{g.regras.map((r) => <li key={r}>{normalizarTexto(r)}</li>)}</ul>
                          </li>
                        ))}
                      </ul>
                    </Recolhido>
                  )}
                  <Recolhido
                    icone="user"
                    tom="neutro"
                    titulo="Trabalhador e ficha médica"
                    resumo={
                      analise.contexto_disponivel === false
                        ? "ainda não chega ao ProntuAI"
                        : [resumoTrabalhador, fichaNaoLida && "ficha não lida"].filter(Boolean).join(" · ") ||
                          "nada marcado"
                    }
                  >
                    {analise.contexto_disponivel === false ? (
                      <p className="sugg-expl">
                        Riscos, atividade crítica e ficha médica ainda não chegam ao ProntuAI. Consulte o documento.
                      </p>
                    ) : (
                      <dl className="kv">
                        {kv.map(([k, v]) => (
                          <Fragment key={k}>
                            <dt>{k}</dt>
                            <dd>{v}</dd>
                          </Fragment>
                        ))}
                      </dl>
                    )}
                  </Recolhido>
                </div>
                </>
                )}
              </section>

              <DetalhesModelo documentoId={analise.analise_id} sugestaoId={analise.sugestao_id ?? null} />
            </div>

            {/* Documento (recolhido por padrão) */}
            <div className="doc" id="tm-doc" ref={docRef}>
              <div className="doc-head">
                <h2 className="eyebrow">
                  {exameDestacado ? `Documento · ${exameDestacado.exame}` : "Documento"}
                </h2>
                <div className="right">
                  <button
                    ref={docHideRef}
                    className="btn"
                    type="button"
                    onClick={() => {
                      focoRef.current = "doc-toggle"
                      setDocAberto(false)
                    }}
                  >
                    <Icone nome="x" />
                    Ocultar
                  </button>
                </div>
              </div>
              {/* O PDF de verdade, no visualizador da Checagem (com busca e marca-texto). */}
              <div className="viewer pdf">
                {pdf?.url ? (
                  <VisualizadorPdf
                    arquivo={pdf.blob}
                    url={pdf.url}
                    titulo="Documento do ASO"
                    destaque={destaque}
                    navegacao={navegacao}
                    carregarTexto={pdf.carregarTexto}
                  />
                ) : (
                  <div className="pdf-msg">
                    {pdf ? "Não foi possível abrir o documento." : "Carregando documento..."}
                  </div>
                )}
              </div>
            </div>

            {/* Decisão */}
            <aside className="side" aria-label="Conduta">
              <div className="side-scroll">
                {/* Sem a sugestão (modelo fora do ar), a exigência aparece sozinha. Com ela, vai dentro da sugestão. */}
                {exigencia && !sug && (
                  <div className="exig" role="note">
                    <h2 className="eyebrow"><Icone nome="alert" />Exigência da regra</h2>
                    <div className={`sugg-val ${exigencia.situacao_aso}`}>
                      {ACAO_EXIGIDA[exigencia.acao] ?? CONDUTA[exigencia.situacao_aso]}
                    </div>
                    <p className="exig-hint">{dicaExigencia}</p>
                    {resumoAcoes}
                  </div>
                )}
                {(sug || !exigencia) && (
                <div className="sugg">
                  <h2 className="eyebrow"><Icone nome="spark" />Sugestão do ProntuAI</h2>
                  {condutaCarregando ? (
                    <p className="sugg-expl sugg-carregando" role="status">
                      <Loader2 className="size-4 animate-spin" aria-hidden="true" />
                      Calculando a sugestão...
                    </p>
                  ) : sug ? (
                    <>
                      <div className={`sugg-val ${sug.situacao_aso}`}>
                        {sugestaoExigida ? ACAO_EXIGIDA[exigencia.acao] ?? CONDUTA[sug.situacao_aso] : CONDUTA[sug.situacao_aso]}
                      </div>
                      {sugestaoExigida && (
                        <p className="exig-hint">{dicaExigencia}</p>
                      )}
                      {resumoAcoes}
                      {!especialidades.length && sug.explicacao && <p className="sugg-expl">{sug.explicacao}</p>}
                      {/* Sem regra que exija, quem sugere é o modelo: a probabilidade explica a sugestão. */}
                      {!sugestaoExigida && medidor}
                      {/* O que pesou aparece também com a regra exigindo: mostra o que mais o médico deve olhar. */}
                      {sug.fatores.length > 0 && (
                        <>
                          <h3>O que pesou</h3>
                          <ul>
                            {sug.fatores.map((f) => <li key={f}>{f}</li>)}
                          </ul>
                        </>
                      )}
                      {!sugestaoExigida && (
                        <>
                          {regrasCliente.length > 0 && (
                            <>
                              <h3>Regra do cliente aplicada</h3>
                              <ul>
                                {regrasCliente.map((r) => (
                                  <li key={`${r.exame_id}-${r.regra}`}>
                                    {r.regra} <span className="eff">→ {CONDUTA[r.efeito] || r.efeito}</span>
                                  </li>
                                ))}
                              </ul>
                            </>
                          )}
                        </>
                      )}
                    </>
                  ) : condutaNaoCalculada ? (
                    <>
                      <div className="sugg-val none">Ainda não calculada</div>
                      <p className="sugg-expl">A sugestão aparece aqui depois que o ProntuAI a calcular para este documento.</p>
                    </>
                  ) : (
                    <>
                      <div className="sugg-val none">Revisão necessária</div>
                      <p className="sugg-expl">
                        {(analise.motivo_sem_sugestao && SEM_SUGESTAO[analise.motivo_sem_sugestao]) ||
                          SUGESTAO_INDISPONIVEL}
                      </p>
                      {analise.restricao_examinador && (
                        <p className="sugg-expl junto">No documento: “{analise.restricao_examinador}”</p>
                      )}
                      {resumoAcoes}
                    </>
                  )}
                </div>
                )}
                <div className="decide">
                  <h2 id="h-dec">Sua decisão</h2>
                  <div className="opts" role="radiogroup" aria-labelledby="h-dec">
                    {(Object.entries(CONDUTA) as [SituacaoAso, string][]).map(([k, v]) => (
                      <label key={k} className={escolha === k ? "opt selected" : "opt"} data-k={k}>
                        <input
                          type="radio"
                          name="conduta"
                          value={k}
                          checked={escolha === k}
                          onChange={() => {
                            setEscolha(k)
                            setDecididoEm(agoraIso())
                          }}
                        />
                        <span className="radio" aria-hidden="true" />
                        <span>{v}</span>
                        {exigencia?.situacao_aso === k ? (
                          <span className="tag exig-tag"><Icone nome="alert" />Exigida</span>
                        ) : (
                          sug && sug.situacao_aso === k && <span className="tag"><Icone nome="spark" />Sugerida</span>
                        )}
                      </label>
                    ))}
                  </div>
                  <div className={libera && pendentes > 0 ? "note show" : "note"} role="alert">
                    {escolha && (
                      <>
                        <Icone nome="alert" />
                        <span>
                          Há {pendentes} pendência{pendentes > 1 ? "s" : ""} no documento. Confira antes de liberar o
                          ASO.
                        </span>
                      </>
                    )}
                  </div>
                  <div className="obs">
                    <label htmlFor="tm-obs">
                      {pedeJustificativa ? (
                        <>Justificativa <span>(obrigatória: a conduta é diferente da exigida)</span></>
                      ) : (
                        <>Observação <span>(opcional)</span></>
                      )}
                    </label>
                    <textarea
                      id="tm-obs"
                      required={pedeJustificativa}
                      aria-invalid={semJustificativa || undefined}
                      placeholder={
                        pedeJustificativa
                          ? "Por que a conduta exigida pela regra não se aplica a este caso"
                          : "Encaminhamento, orientação ou motivo da decisão"
                      }
                      value={obs}
                      onChange={(e) => {
                        setObs(e.target.value)
                        setObsEditada(true)
                        setDecididoEm(agoraIso())
                      }}
                    />
                  </div>
                </div>
              </div>
              <div className="side-foot">
                <button
                  className="submit"
                  type="button"
                  disabled={somenteLeitura || !escolha || enviando || semJustificativa || condutaCarregando}
                  onClick={async () => {
                    if (somenteLeitura || !escolha || enviando || semJustificativa || condutaCarregando) return
                    const agora = agoraIso()
                    setDecididoEm(agora)
                    setEnviando(true)
                    let ok = true
                    try {
                      ok = (await onRegistrar?.({ ...buildPayload(), decidido_em: agora })) !== false
                    } catch {
                      ok = false
                    }
                    setEnviando(false)
                    if (ok) {
                      setRegistrado(escolha)
                      mostrarToast("Decisão registrada", true)
                    } else {
                      mostrarToast("Não foi possível registrar a decisão. Tente de novo.", false)
                    }
                  }}
                >
                  Registrar decisão
                </button>
                <div className="foot-hint">{footHint}</div>
              </div>
            </aside>
          </div>
        </div>
      </div>
      <div className={toastMsg.visivel ? "toast show" : "toast"} role="status">
        {toastMsg.ok && <Icone nome="check" />}
        <span>{toastMsg.texto}</span>
      </div>
    </div>
  )
}
