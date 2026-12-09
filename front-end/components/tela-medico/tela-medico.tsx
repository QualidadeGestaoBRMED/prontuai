"use client"

import * as DialogPrimitive from "@radix-ui/react-dialog"
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react"
import { foraDaFaixa } from "@/components/exames-comparativo-table"
import { CheckIcon, LinkIcon, Loader2 } from "lucide-react"
import { useCopiarLink } from "@/components/botao-copiar-link"
import { VisualizadorPdf, type ControleNavegacao, type Destaque } from "@/components/visualizador-pdf"
import type { ParametroLido } from "@/types/normalidade"
import { rotuloTipoExame } from "./documento-medico"
import { DetalhesModelo } from "./detalhes-modelo"
import type {
  AlteracaoLaudo,
  Analise,
  DecisaoMedico,
  ExamePrevisto,
  MotivoSemSugestao,
  NormalidadeExame,
  ReferenciaCliente,
  RegraDisparada,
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

/** Uma regra que disparou: exame, o que foi lido e o texto da regra. */
function ItemRegra({ d, comAcoes }: { d: RegraDisparada; comAcoes?: boolean }) {
  return (
    <li>
      <b>{nomeExame(d.exame)}</b>
      {d.lido ? `: ${d.lido}` : ""}
      <span className="eff">
        {" "}· regra: {d.motivo}
        {comAcoes && d.acoes.length > 0 ? ` (${d.acoes.map((a) => ACAO_REGRA[a] ?? a).join(", ")})` : ""}
      </span>
      {d.aviso && <span className="regra-aviso">{d.aviso}</span>}
    </li>
  )
}

/**
 * Seção recolhível do bloco "O que as regras pedem": o título com a contagem fica sempre à vista e o conteúdo abre no
 * clique (algumas regras do cliente têm parágrafos inteiros; 09/12/2026).
 */
function Secao({ titulo, qtd, children }: { titulo: string; qtd: number; children: ReactNode }) {
  return (
    <details className="secao">
      <summary>
        <Icone nome="chev" />
        <span>{titulo}</span>
        <span className="qtd">{qtd}</span>
      </summary>
      <div className="secao-corpo">{children}</div>
    </details>
  )
}

// Enquanto a API de conduta não existe, toda análise cai aqui.
const SUGESTAO_INDISPONIVEL =
  "A sugestão de conduta do ProntuAI ainda não está disponível. Decida a partir dos exames e do documento."

/** "Glicose 192 mg/dL", com o valor como saiu no laudo. */
function valorParametro(p: ParametroLido): string {
  const valor = p.valor_texto ?? (p.valor != null ? String(p.valor) : "")
  return `${p.nome} ${valor}${p.unidade && valor ? " " + p.unidade : ""}`.trim()
}

// Nos exames normais, quantos valores aparecem antes do "+N".
const VALORES_NORMAIS = 3

const ACAO_REGRA: Record<string, string> = {
  inapto: "inapto",
  reter_aso: "reter o ASO",
  encaminhar: "encaminhar",
  avaliar_individualmente: "avaliar individualmente",
  comunicado: "comunicar a empresa",
}

/**
 * A regra da empresa para o parâmetro, ao lado da faixa do laudo ("Regra Modec: ACIMA DE 350 mg/dL"): a faixa do
 * laboratório diz se o valor é normal; a da empresa, o que ela exige. Disparou: a ação vem junto, em destaque.
 */
function RegraDoCliente({ empresa, regra }: { empresa: string; regra: ReferenciaCliente }) {
  return (
    <div className={regra.disparou ? "cli hit" : "cli"}>
      Regra {empresa}: {regra.referencia || regra.alteracao}
      {regra.disparou && regra.acoes.length ? ` → ${regra.acoes.map((a) => ACAO_REGRA[a] ?? a).join(", ")}` : ""}
    </div>
  )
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
}

type NomeIcone = "check" | "x" | "up" | "down" | "help" | "alert" | "file" | "chev" | "spark"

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
  /** "3 de 12": o documento na lista, quando a revisão tem setas para o anterior e o próximo. */
  posicaoNaLista?: string
  /** Grava a decisão; `false` (ou erro) mantém a tela sem o selo "Registrado" e avisa. */
  onRegistrar?: (decisao: DecisaoMedico) => Promise<boolean> | boolean | void
  /** Avisa quando o documento abre ou fecha: a tela alarga, e as setas de fora acompanham a borda. */
  onDocumentoAberto?: (aberto: boolean) => void
}

export function TelaMedico({
  analise,
  paciente,
  pdf,
  onFechar,
  decisaoRegistrada = null,
  condutaCarregando = false,
  posicaoNaLista,
  onRegistrar,
  onDocumentoAberto,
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
  // Faltante fica fora dos "Pontos de atenção", numa seção recolhida como a dos normais (09/12/2026): o que o médico
  // decide é a alteração. Ele continua pendência no aviso antes de liberar.
  const atencao = itens.filter((i) => i.tipo === "alterado" || i.tipo === "inconclusivo")
  const naoEncontrados = itens.filter((i) => i.tipo === "faltante")
  const normais = itens.filter((i) => i.tipo === "normal")
  const pendentes = naoEncontrados.length + atencao.filter((i) => i.tipo === "inconclusivo").length

  // Documento, recolhido por padrão
  const [docAberto, setDocAberto] = useState(false)
  useEffect(() => {
    onDocumentoAberto?.(docAberto)
  }, [docAberto, onDocumentoAberto])
  // O exame da última ida pela "Pág. N". `chave` muda a cada clique, para o
  // visualizador rolar e marcar de novo.
  const [destaque, setDestaque] = useState<(Destaque & { exame: string; indice: number }) | null>(null)
  const [fixAbertos, setFixAbertos] = useState<Record<string, boolean>>({})
  const [correcoes, setCorrecoes] = useState<Record<string, string>>({})
  const [escolha, setEscolha] = useState<SituacaoAso | null>(null)
  const [obs, setObs] = useState("")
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
  const regrasDoParametro = (chave: string, mostradas: Set<string>, soDisparadas = false): ReactNode[] =>
    (refsCliente?.regras ?? [])
      .filter((r) => r.chaves.includes(chave) && !mostradas.has(r.regra_id) && (!soDisparadas || r.disparou))
      .map((r) => {
        mostradas.add(r.regra_id)
        return <RegraDoCliente key={r.regra_id} empresa={refsCliente!.empresa} regra={r} />
      })

  const renderItem = ({ p, n, tipo, laudo: l, regras }: Item) => {
    let ico: ReactNode
    let detail: ReactNode
    const mostradas = new Set<string>()
    if (l) {
      // Exame de laudo: o que foi lido e as regras da empresa que dispararam sobre ele.
      ico = <span className="ico bad"><Icone nome="alert" /></span>
      const daEmpresa = (analise.regras_disparadas ?? []).filter((d) => (d.chaves ?? []).includes(l.chave))
      detail = (
        <>
          <span className="val">{l.texto}</span>
          {l.aviso && <span className="regra-aviso">{l.aviso}</span>}
          {daEmpresa.map((d) => (
            <div key={d.regra_id} className="cli hit">
              Regra {refsCliente?.empresa ?? "do cliente"}: {d.motivo}
              {d.acoes.length ? ` → ${d.acoes.map((a) => ACAO_REGRA[a] ?? a).join(", ")}` : ""}
            </div>
          ))}
        </>
      )
    } else if (regras) {
      ico = <span className="ico bad"><Icone nome="alert" /></span>
      detail = regras.map((d) => (
        <div key={d.regra_id}>
          {d.lido && <span className="val">{d.lido} </span>}
          <span className="cli hit" style={{ display: "inline" }}>
            Regra {refsCliente?.empresa ?? "do cliente"}: {d.motivo}
            {d.acoes.length ? ` → ${d.acoes.map((a) => ACAO_REGRA[a] ?? a).join(", ")}` : ""}
          </span>
        </div>
      ))
    } else if (tipo === "faltante") {
      ico = <span className="ico bad"><Icone nome="x" /></span>
      detail = "Previsto no pedido, não encontrado no documento."
    } else if (tipo === "alterado" && n?.parametros) {
      // Um valor por parâmetro fora da faixa (o hemograma pode ter vários).
      ico = <span className="ico bad"><Icone nome={n.direcao === "abaixo" ? "down" : "up"} /></span>
      detail = n.parametros.filter(alterado).map((par) => (
        <div key={par.chave}>
          <span className="val">{valorParametro(par)}</span>{" "}
          <span className="dir">{par.situacao === "acima" || par.situacao === "abaixo" ? par.situacao : "alterado"}</span>
          {/* Com regra da empresa, a referência que decide é a dela (logo abaixo); a do laudo fica só de contexto. */}
          {par.referencia ? (pelaEmpresa(par) === null ? ` · ref. ${par.referencia}` : ` · laudo: ${par.referencia}`) : ""}
          {regrasDoParametro(par.chave, mostradas)}
        </div>
      ))
    } else if (tipo === "alterado" && n) {
      const abaixo = n.direcao === "abaixo"
      ico = <span className="ico bad"><Icone nome={abaixo ? "down" : "up"} /></span>
      detail = (
        <>
          <span className="val">{n.valor}{n.unidade ? " " + n.unidade : ""}</span>{" "}
          <span className="dir">{abaixo ? "abaixo" : "acima"}</span>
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
              {lidos.slice(0, VALORES_NORMAIS).map(valorParametro).join(" · ")}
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

    const id = p.exame_id
    const fix = n ? (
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

    const page = p.pagina ? (
      <button
        className="btn page-btn"
        type="button"
        aria-label={`Ver ${p.exame} na página ${p.pagina}`}
        onClick={() => irPara(p)}
      >
        <Icone nome="file" />
        Pág. {p.pagina}
      </button>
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
      <li key={id} className={ativo ? "issue active" : "issue"} data-pg={p.pagina || ""}>
        {ico}
        <span className="name">{p.exame}</span>
        {page}
        <div className="detail">{detail}</div>
        {origem}
        {fix}
      </li>
    )
  }

  // Trabalhador e ficha
  const kv: [string, ReactNode][] = [
    ["Riscos", ctx.riscos.join(", ") || "Nenhum"],
    [
      "Atividade crítica",
      ctx.atividades_criticas.length
        ? ctx.atividades_criticas.map((a) => (
            <span key={a} className="badge bad"><Icone nome="alert" />{ATIVIDADE[a] || a}</span>
          ))
        : "Nenhuma",
    ],
    [
      "Ficha médica",
      ctx.ficha_medica.map((f) => (
        <span key={f.campo} className="pair">
          <span>{CAMPO_FICHA[f.campo] || f.campo}:</span>{" "}
          <b className={f.valor === "nao_informado" ? "na" : ""}>{VALOR_FICHA[f.valor] || f.valor}</b>
        </span>
      )),
    ],
  ]
  if (ctx.particularidades.length) kv.push(["Regra do cliente", ctx.particularidades.join("; ")])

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
        {analise.confianca_calibrada ? "" : " · não calibrada"}
      </span>
    </div>
  )

  // Decisão
  const libera = escolha === "LIBERADO" || escolha === "LIBERADO_COM_ENCAMINHAMENTO"
  // Exigência de regra (contrato v3.1): outra conduta, inclusive mais rígida, só com justificativa.
  const exigencia = analise.acao_obrigatoria ?? null
  // O que as regras pedem (contrato v6): as que exigem a conduta vão no bloco da exigência; as demais, no resumo.
  const disparadas = analise.regras_disparadas ?? []
  const exigiram = exigencia ? disparadas.filter((d) => exigencia.origem.includes(d.regra_id)) : []
  const outrasRegras = disparadas.filter((d) => !exigiram.includes(d))
  // Na sugestão, só as regras do cliente que não estão já na exigência (senão a mesma regra aparece duas vezes).
  const regrasCliente = (sug?.regras_cliente ?? []).filter((r) => !disparadas.some((d) => d.regra_id === r.exame_id))
  // A sugestão é a própria exigência da regra (como no artifact das regras por empresa): "Reter o ASO".
  const sugestaoExigida = !!exigencia && !!sug && sug.situacao_aso === exigencia.situacao_aso
  const comunicar = Array.from(new Set(disparadas.filter((d) => d.acoes.includes("comunicado")).map((d) => d.exame)))
  const especialidades = analise.especialidades_sugeridas ?? []
  const manuais = (analise.regras_manuais_do_caso ?? []).filter((g) => g.avaliavel)
  const manuaisSemAvaliacao = (analise.regras_manuais_do_caso ?? []).filter((g) => !g.avaliavel)
  const pedeJustificativa = !!exigencia && !!escolha && escolha !== exigencia.situacao_aso
  const semJustificativa = pedeJustificativa && !obs.trim()
  const footHint = condutaCarregando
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
              <section aria-labelledby="h-att">
                <h2 className="eyebrow" id="h-att">
                  Pontos de atenção {atencao.length > 0 && <span className="badge bad">{atencao.length}</span>}
                </h2>
                <ul className="issues">
                  {atencao.length ? (
                    atencao.map(renderItem)
                  ) : (
                    <li className="issue">
                      <span className="ico ok"><Icone nome="check" /></span>
                      <span className="name">Nada fora do esperado</span>
                    </li>
                  )}
                </ul>
                {naoEncontrados.length > 0 && (
                  <details className="more">
                    <summary>
                      <Icone nome="chev" />
                      <span>
                        {`${naoEncontrados.length} exame${naoEncontrados.length > 1 ? "s" : ""} não encontrado${
                          naoEncontrados.length > 1 ? "s" : ""
                        }`}
                      </span>
                    </summary>
                    <ul className="issues">{naoEncontrados.map(renderItem)}</ul>
                  </details>
                )}
                {normais.length > 0 && (
                  <details className="more">
                    <summary>
                      <Icone nome="chev" />
                      <span>{`${normais.length} exame${normais.length > 1 ? "s" : ""} sem alteração`}</span>
                    </summary>
                    <ul className="issues">{normais.map(renderItem)}</ul>
                  </details>
                )}
              </section>

              <section aria-labelledby="h-ctx">
                <h2 className="eyebrow" id="h-ctx">Trabalhador e ficha médica</h2>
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
                    {exigiram.length > 0 ? (
                      <ul className="regras-lista">
                        {exigiram.map((d) => <ItemRegra key={d.regra_id} d={d} />)}
                      </ul>
                    ) : (
                      exigencia.motivo && <p className="sugg-expl">{exigencia.motivo}</p>
                    )}
                    <p className="exig-hint">Para registrar outra conduta, a justificativa é obrigatória.</p>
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
                        <p className="exig-hint">
                          Exigida pela regra do cliente: para registrar outra conduta, a justificativa é obrigatória.
                        </p>
                      )}
                      {!sugestaoExigida && medidor}
                      {disparadas.length > 0 && (
                        <>
                          <h3>Alterações</h3>
                          <ul className="regras-lista">
                            {disparadas.map((d) => <ItemRegra key={d.regra_id} d={d} comAcoes />)}
                          </ul>
                        </>
                      )}
                      {sug.explicacao && (
                        <>
                          {disparadas.length > 0 && <h3>Encaminhamento a especialista</h3>}
                          <p className={disparadas.length > 0 ? "sugg-expl junto" : "sugg-expl"}>{sug.explicacao}</p>
                        </>
                      )}
                      {comunicar.length > 0 && (
                        <>
                          <h3>Comunicado de alteração</h3>
                          <p className="sugg-expl junto">Enviar à empresa: {comunicar.map(nomeExame).join(", ")}</p>
                        </>
                      )}
                      {sugestaoExigida && (
                        <>
                          <h3>Modelo</h3>
                          {medidor}
                        </>
                      )}
                      <h3>O que pesou</h3>
                      <ul>
                        {sug.fatores.map((f) => <li key={f}>{f}</li>)}
                      </ul>
                      {!!sug.contexto?.length && (
                        <>
                          <h3>Contexto considerado</h3>
                          <ul>
                            {sug.contexto.map((f) => <li key={f}>{f}</li>)}
                          </ul>
                        </>
                      )}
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
                    </>
                  )}
                </div>
                )}
                {((!sug && (especialidades.length > 0 || outrasRegras.length > 0 || comunicar.length > 0)) ||
                  manuais.length > 0 ||
                  manuaisSemAvaliacao.length > 0) && (
                  <div className="sugg regras">
                    <h2 className="eyebrow"><Icone nome="alert" />O que as regras pedem</h2>
                    {!sug && especialidades.length > 0 && (
                      <Secao titulo="Encaminhar para" qtd={especialidades.length}>
                        <ul>
                          {especialidades.map((e) => (
                            <li key={e.especialidade}>
                              {e.nome}
                              <span className="eff">
                                {e.pela_regra
                                  ? " · regra"
                                  : ` · modelo${e.prob_modelo != null ? ` (${Math.round(e.prob_modelo * 100)}%)` : ""}`}
                              </span>
                            </li>
                          ))}
                        </ul>
                      </Secao>
                    )}
                    {!sug && comunicar.length > 0 && (
                      <Secao titulo="Comunicar a empresa" qtd={comunicar.length}>
                        <ul>
                          {comunicar.map((e) => <li key={e}>{nomeExame(e)}</li>)}
                        </ul>
                      </Secao>
                    )}
                    {!sug && outrasRegras.length > 0 && (
                      <Secao titulo="Outras regras que dispararam" qtd={outrasRegras.length}>
                        <ul className="regras-lista">
                          {outrasRegras.map((d) => <ItemRegra key={d.regra_id} d={d} comAcoes />)}
                        </ul>
                      </Secao>
                    )}
                    {manuais.length > 0 && (
                      <Secao titulo="Regra manual do cliente: conferir no laudo" qtd={manuais.length}>
                        <ul className="regras-lista">
                          {manuais.map((g) => (
                            <li key={g.exame}>
                              {/* Cada exame abre as regras dele: na linha, só o exame e o que foi lido. */}
                              <details className="item-regra">
                                <summary>
                                  <Icone nome="chev" />
                                  <span>
                                    <b>{nomeExame(g.exame)}</b>
                                    {g.lido ? `: ${g.lido}` : ""}
                                  </span>
                                </summary>
                                {g.aviso && <span className="regra-aviso">{g.aviso}</span>}
                                <ul className="regra-manual">{g.regras.map((r) => <li key={r}>{r}</li>)}</ul>
                              </details>
                            </li>
                          ))}
                        </ul>
                      </Secao>
                    )}
                    {manuaisSemAvaliacao.length > 0 && (
                      <Secao
                        titulo="Regras do cliente sem avaliação automática"
                        qtd={manuaisSemAvaliacao.reduce((n, g) => n + g.regras.length, 0)}
                      >
                        <ul className="regras-lista">
                          {manuaisSemAvaliacao.map((g) => (
                            <li key={g.exame}>
                              <details className="item-regra">
                                <summary>
                                  <Icone nome="chev" />
                                  <span><b>{nomeExame(g.exame)}</b> · {g.regras.length}</span>
                                </summary>
                                <ul className="regra-manual">{g.regras.map((r) => <li key={r}>{r}</li>)}</ul>
                              </details>
                            </li>
                          ))}
                        </ul>
                      </Secao>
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
                  disabled={!escolha || enviando || semJustificativa || condutaCarregando}
                  onClick={async () => {
                    if (!escolha || enviando || semJustificativa || condutaCarregando) return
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
