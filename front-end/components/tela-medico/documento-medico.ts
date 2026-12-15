import { foraDaFaixa } from "@/components/exames-comparativo-table"
import type { DocumentApi } from "@/types/document"
import type { Localizacao } from "@/types/localizacao"
import type { FaltanteEncontrado, ParametroLido } from "@/types/normalidade"
import type { TabelaComparacaoItem } from "@/types/process"
import type { Analise, DocumentoAprovado, ExamePrevisto, NormalidadeExame, RegraDisparada, SituacaoAso } from "./tipos"

/**
 * Ponte entre o que já existe (documento aprovado na Checagem + leitura de
 * normalidade pela faixa do laudo) e o contrato da tela, enquanto a API de
 * conduta não existe. A sugestão de conduta fica de fora: a tela mostra o
 * aviso genérico de "ainda não disponível".
 */

/** Leitura de normalidade por nome de exame, como `useNormalidade` entrega. */
export type NormalidadePorExame = Record<string, ParametroLido[]>

/** A leitura de um documento como a lista guarda: os valores por exame e os faltantes com o laudo no documento. */
export type LeituraMedico = { porExame: NormalidadePorExame; encontrados: FaltanteEncontrado[] }

const texto = (v: unknown): string | null => (typeof v === "string" && v.trim() ? v.trim() : null)

export function paraDocumentoAprovado(doc: DocumentApi): DocumentoAprovado {
  const payload = (doc.result_payload && typeof doc.result_payload === "object" ? doc.result_payload : {}) as Record<
    string,
    unknown
  >
  const brmed = (payload.brmed_result && typeof payload.brmed_result === "object" ? payload.brmed_result : {}) as Record<
    string,
    unknown
  >
  const tabela = (Array.isArray(payload.tabela_comparacao) ? payload.tabela_comparacao : []) as TabelaComparacaoItem[]
  const cpf = (doc.cpf || "").replace(/\D/g, "")
  return {
    documento_id: doc.id,
    filename: doc.filename,
    paciente_cpf: cpf || null,
    paciente_nome: texto(payload.patient_name),
    // O enviado pelo médico não é de clínica e não passou por revisor: chegou à Conduta Médica quando foi enviado.
    clinica: doc.origem === "medico" ? "Enviado pelo médico" : (doc.clinic_name ?? null),
    enviado_em: doc.uploaded_at ?? null,
    aprovado_em: doc.reviewed_at ?? (doc.origem === "medico" ? (doc.uploaded_at ?? null) : null),
    decisao: (doc.conduta_decisao as SituacaoAso | null | undefined) ?? null,
    observacao_revisor: texto(doc.observacao_encaminhamento),
    tipo_exame: texto(brmed.tipo_pedido_exame),
    pedido_exame_id: brmed.pedido_exame_id != null ? String(brmed.pedido_exame_id) : null,
    exames: tabela
      .filter((t) => t.status !== "extra_no_ocr")
      .map((t) => ({ exame: t.exame, encontrado: t.status !== "faltante" })),
    extras: tabela.filter((t) => t.status === "extra_no_ocr").map((t) => t.exame),
  }
}

/** "PERIÓDICO SEMESTRAL" → "Periódico semestral". */
export function rotuloTipoExame(tipo: string | null | undefined): string {
  if (!tipo) return "—"
  const minusculo = tipo.replace(/_/g, " ").toLocaleLowerCase("pt-BR")
  return minusculo.charAt(0).toLocaleUpperCase("pt-BR") + minusculo.slice(1)
}

const temCaixa = (l: Localizacao | null | undefined): l is Localizacao => !!l?.caixas?.length

/**
 * Onde o exame aparece no PDF. Com valor fora da faixa, SÓ os valores
 * alterados: o "Pág. N" leva ao primeiro e a navegação do médico passa só por
 * eles (decisão de 25/11; a Checagem continua com todas as ocorrências). Sem
 * valor alterado com posição, as ocorrências do próprio exame, senão o
 * primeiro valor lido: servem só ao "Pág. N".
 */
function ocorrenciasDo(
  parametros: ParametroLido[],
  doExame: Localizacao[] | undefined,
): { ocorrencias: Localizacao[]; alteradas: boolean } {
  const alterados = parametros.filter(foraDaFaixa).map((p) => p.localizacao).filter(temCaixa)
  if (alterados.length) return { ocorrencias: alterados, alteradas: true }
  const exame = (doExame ?? []).filter(temCaixa)
  if (exame.length) return { ocorrencias: exame, alteradas: false }
  const lido = parametros.map((p) => p.localizacao).find(temCaixa)
  return { ocorrencias: lido ? [lido] : [], alteradas: false }
}

function paraNormalidade(exame: string, parametros: ParametroLido[], pagina: number | null): NormalidadeExame {
  const alterados = parametros.filter(foraDaFaixa)
  // Direção só quando todos os alterados apontam para o mesmo lado.
  const direcoes = new Set(alterados.map((p) => p.situacao))
  const direcao = direcoes.size === 1 && (direcoes.has("acima") || direcoes.has("abaixo"))
    ? (alterados[0].situacao as "acima" | "abaixo")
    : null
  return {
    exame_id: exame,
    exame,
    classificacao: alterados.length ? "alterado" : "normal",
    direcao,
    desvio: null,
    valor: null,
    unidade: null,
    faixa_referencia: null,
    pagina,
    parametros,
  }
}

/**
 * A `Analise` da tela a partir do documento e da leitura de normalidade. Sem
 * leitura (rota fora do ar ou desligada), os exames entram só com presença.
 *
 * O faltante com o laudo no documento (`encontrados`: valor lido ou parecer do
 * revisor) entra como encontrado, com os valores lidos e a marca de onde veio a
 * prova. É a mesma regra que tira o exame da trava da conduta.
 */
export function montarAnalise(
  doc: DocumentoAprovado,
  normalidade: NormalidadePorExame | null,
  localizacoes: Record<string, Localizacao[]>,
  encontrados: FaltanteEncontrado[] = [],
): Analise {
  const exames: ExamePrevisto[] = []
  const normalidades: NormalidadeExame[] = []
  const achados = new Map(encontrados.map((e) => [e.exame, e]))
  const incluir = (exame: string, encontrado: boolean) => {
    const achado = encontrado ? undefined : achados.get(exame)
    if (achado) encontrado = true
    const parametros = (achado ? achado.parametros : encontrado && normalidade?.[exame]) || []
    const { ocorrencias, alteradas } = encontrado
      ? ocorrenciasDo(parametros, localizacoes[exame])
      : { ocorrencias: [], alteradas: false }
    const pagina = ocorrencias[0]?.pagina ?? null
    exames.push({
      exame_id: exame,
      exame,
      encontrado,
      pagina,
      ocorrencias,
      ocorrencias_alteradas: alteradas,
      ...(achado ? { encontrado_por: achado.motivo } : {}),
    })
    if (parametros.length) normalidades.push(paraNormalidade(exame, parametros, pagina))
  }
  doc.exames.forEach((e) => incluir(e.exame, e.encontrado))
  // Além do previsto, só o que tem valor fora da faixa: o resto não muda a conduta.
  doc.extras.filter((e) => normalidade?.[e]?.some(foraDaFaixa)).forEach((e) => incluir(e, true))
  // Sem exames do BR NET (expedição já fechada), a leitura vem pelos exames do
  // próprio PDF: eles entram como encontrados, como na Checagem.
  if (semBrnet(doc)) Object.keys(normalidade ?? {}).forEach((e) => incluir(e, true))

  return {
    analise_id: doc.documento_id,
    status: "concluido",
    observacao_revisor: doc.observacao_revisor,
    pedido_exame_id: doc.pedido_exame_id,
    origem_pedido: "encontrado",
    versao_modelo: "",
    confianca_calibrada: false,
    disponivel_ate: "",
    decisao_ate: "",
    contexto: {
      empresa: null,
      tipo_exame: doc.tipo_exame,
      funcao: null,
      riscos: [],
      atividades_criticas: [],
      particularidades: [],
      ficha_medica: [],
    },
    presenca_exames: { todos_encontrados: exames.every((e) => e.encontrado), exames },
    normalidade: normalidades,
    conduta_sugerida: null,
    motivo_sem_sugestao: null,
    contexto_disponivel: false,
  }
}

/** Documento sem Comparação Detalhada: a consulta ao BR NET não trouxe exames. */
const semBrnet = (doc: DocumentoAprovado) => doc.exames.length === 0 && doc.extras.length === 0

/** O mínimo de uma regra disparada para a lista contá-la (rota `conduta-sugerida/regras`, STC-1260). */
export type RegraNoPedido = Pick<RegraDisparada, "regra_id" | "origem" | "exame" | "chaves">

/**
 * A mesma conta do "Pontos de atenção" do modal: exame com valor fora da faixa ou
 * com regra disparada sobre um valor dele (pelas `chaves`, como o modal), mais as
 * regras que não leem nenhum valor mostrado (PA, IMC, peso, ficha, laudo), uma
 * por exame da regra. Faltante não conta desde 09/12/2026: na tela ele fica na
 * seção recolhida "não encontrados", fora dos pontos de atenção.
 */
export function contarPontos(
  doc: DocumentoAprovado,
  normalidade: NormalidadePorExame | null,
  regras: RegraNoPedido[] | null = null,
): number {
  const lidos = semBrnet(doc)
    ? Object.keys(normalidade ?? {})
    : [...doc.exames.filter((e) => e.encontrado).map((e) => e.exame), ...doc.extras]
  const chavesDaRegra = new Set((regras ?? []).flatMap((r) => r.chaves ?? []))
  const comPonto = lidos.filter((e) =>
    (normalidade?.[e] ?? []).some((par) => foraDaFaixa(par) || chavesDaRegra.has(par.chave)),
  )
  const chavesMostradas = new Set(lidos.flatMap((e) => (normalidade?.[e] ?? []).map((par) => par.chave)))
  const soltas = new Set(
    (regras ?? []).filter((r) => !(r.chaves ?? []).some((c) => chavesMostradas.has(c))).map((r) => r.exame),
  )
  return new Set(comPonto).size + soltas.size
}
