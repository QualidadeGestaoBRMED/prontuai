"use client"

import { useEffect, useRef, useState } from "react"

import ExamesComparativoTable, {
  CelulaNormalidade,
  ExamesComparativoTableProps,
  ehLaudo,
  foraDaFaixa,
} from "@/components/exames-comparativo-table"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { authFetch } from "@/lib/auth-fetch"
import { API_ENDPOINTS } from "@/lib/config"
import { FaltanteEncontrado, NormalidadeDocumento, OrigemNormalidade, ParametroLido } from "@/types/normalidade"
import { TabelaComparacaoItem } from "@/types/process"

export type EstadoNormalidade =
  | { fase: "carregando" }
  | {
      fase: "pronta"
      porExame: Record<string, ParametroLido[]>
      origem?: OrigemNormalidade
      /** Faltantes com o laudo no documento: só a tela do médico usa; a Checagem não muda. */
      encontrados?: FaltanteEncontrado[]
    }
  // Rota desligada, sem permissão ou fora do ar: a tabela fica como era.
  | { fase: "indisponivel" }

/**
 * Os valores lidos no laudo para cada exame, por nome do exame (a coluna
 * "Normalidade"). Vêm de uma rota própria, e não do documento, porque são
 * calculados na hora com as faixas em vigor: ajustar uma faixa vale também para
 * o que já foi processado. É um hook à parte porque o modal precisa da leitura
 * antes do `return null` (os hooks não podem depender de haver documento) e
 * para seguir a ordem da tabela no botão que passa de exame em exame.
 */
/** Laboratório e conclusão dos laudos por nome do exame: a coluna "Normalidade" mostra os dois (18/12/2026). */
function juntarLaudos(dados: NormalidadeDocumento): Record<string, ParametroLido[]> {
  const porExame: Record<string, ParametroLido[]> = Object.fromEntries(
    dados.itens.map((item) => [item.exame, item.parametros]),
  )
  for (const item of dados.laudos ?? []) porExame[item.exame] = [...(porExame[item.exame] ?? []), ...item.parametros]
  return porExame
}

export function useNormalidade(documentId?: string | null, versao = 0): EstadoNormalidade {
  const [estado, setEstado] = useState<EstadoNormalidade>({ fase: "carregando" })
  // `versao` muda depois de uma correção do revisor: relê o mesmo documento sem voltar a "Lendo…".
  const ultimoDocumento = useRef<string | null | undefined>(undefined)

  useEffect(() => {
    if (ultimoDocumento.current !== documentId) setEstado({ fase: "carregando" })
    ultimoDocumento.current = documentId
    if (!documentId) return
    let ativo = true
    authFetch(API_ENDPOINTS.DOCUMENT_NORMALIDADE(documentId))
      .then(async (resposta) => {
        if (!resposta.ok) throw new Error(String(resposta.status))
        const dados: NormalidadeDocumento = await resposta.json()
        if (!ativo) return
        if (!dados.habilitada) return setEstado({ fase: "indisponivel" })
        setEstado({
          fase: "pronta",
          porExame: juntarLaudos(dados),
          origem: dados.origem ?? "brnet",
          encontrados: dados.faltantes_encontrados ?? [],
        })
      })
      .catch(() => {
        // Informativo: a checagem segue sem a coluna.
        if (ativo) setEstado({ fase: "indisponivel" })
      })
    return () => {
      ativo = false
    }
  }, [documentId, versao])

  return estado
}

/**
 * Os exames da comparação em duas partes, na linguagem de quem confere a grade
 * do BRNET: os **previstos no BRNET** (o que está na timeline do atendimento) e,
 * numa seção à parte e fechada, os que vieram no prontuário **além do previsto**.
 * Antes ficava tudo numa tabela só ("Comparação Detalhada"), e o "Extra no OCR"
 * no meio dos previstos confundia a conferência. As duas tabelas levam a coluna
 * "Normalidade": o valor lido no laudo e se está dentro da faixa de referência.
 *
 * A seção dos além do previsto abre sozinha quando o destaque no PDF chega num
 * deles (pelo botão que passa de exame em exame), para a linha selecionada não
 * ficar escondida. Abre já no render em que o destaque chega, e não num efeito
 * depois: a tabela rola até a linha em seguida, e a linha precisa estar à vista.
 *
 * `localizar` liga o atalho até o PDF: a linha do exame e o valor lido levam
 * ao trecho no documento (ver `ExamesComparativoTable`).
 */
export function ComparacaoDetalhada({
  tabela,
  estado,
  localizar,
  corrigir,
}: {
  tabela: TabelaComparacaoItem[]
  estado: EstadoNormalidade
  localizar?: ExamesComparativoTableProps["localizar"]
  /** Liga a correção do valor lido (o revisor na Checagem). */
  corrigir?: ExamesComparativoTableProps["corrigir"]
}) {
  // Sem exames do BR NET (expedição já fechada, pedido não encontrado, consulta
  // fora do ar) não há o que comparar. Só o envio do médico lê o laudo pelos
  // exames do próprio PDF (a rota responde `origem: "documento"`); o envio de
  // clínica fica só com o aviso de expedição, como sempre (15/12/2026).
  if (tabela.length === 0) {
    if (estado.fase !== "pronta" || estado.origem !== "documento") return null
    return <ValoresLidosSemBrnet estado={estado} localizar={localizar} corrigir={corrigir} />
  }
  return <ComparacaoComBrnet tabela={tabela} estado={estado} localizar={localizar} corrigir={corrigir} />
}

function SeloForaDaFaixa({ estado }: { estado: EstadoNormalidade }) {
  const alterados =
    // Só laboratório: laudo alterado não tem faixa.
    estado.fase === "pronta" ? Object.values(estado.porExame).flat().filter((p) => foraDaFaixa(p) && !ehLaudo(p)).length : 0
  if (alterados === 0) return null
  return (
    <span className="rounded-md border border-red-300 bg-red-100 px-2 py-0.5 text-xs font-medium text-red-700">
      {alterados} {alterados === 1 ? "valor fora da faixa" : "valores fora da faixa"}
    </span>
  )
}

/**
 * Os valores lidos no laudo quando o documento não tem Comparação Detalhada. É a
 * mesma leitura da coluna "Normalidade", com os exames vindos do PDF e não do BR
 * NET; um valor cujo exame o OCR não listou aparece com o nome do parâmetro.
 * Continua só informativo: não muda status nem decisão.
 */
function ValoresLidosSemBrnet({
  estado,
  localizar,
  corrigir,
}: {
  estado: EstadoNormalidade
  localizar?: ExamesComparativoTableProps["localizar"]
  corrigir?: ExamesComparativoTableProps["corrigir"]
}) {
  const itens = estado.fase === "pronta" ? Object.entries(estado.porExame) : []
  const comPosicao = itens.some(([, parametros]) => parametros.some((p) => p.localizacao))
  return (
    <div>
      <h4 className="mb-1 flex flex-wrap items-center gap-2 font-semibold">
        Valores lidos no laudo
        <SeloForaDaFaixa estado={estado} />
      </h4>
      <p className="mb-3 text-xs text-muted-foreground">
        Sem exames do BR NET para este atendimento (por exemplo, expedição já fechada). Os exames abaixo vêm do
        próprio PDF.
      </p>
      {estado.fase === "carregando" && <p className="text-xs text-muted-foreground">Lendo…</p>}
      {estado.fase === "indisponivel" && (
        <p className="text-xs text-muted-foreground">Leitura dos valores indisponível no momento.</p>
      )}
      {estado.fase === "pronta" && itens.length === 0 && (
        <p className="text-xs text-muted-foreground">Nenhum valor de exame de laboratório lido no PDF.</p>
      )}
      {itens.length > 0 && (
        <div className="mb-4 overflow-hidden rounded-md border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-[40%]">Exame no prontuário</TableHead>
                <TableHead className="text-left">
                  Normalidade
                  {localizar?.onLocalizarValor && comPosicao && (
                    <span className="ml-1.5 text-[11px] font-normal text-muted-foreground">· clique no valor para vê-lo no PDF</span>
                  )}
                </TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {[...itens]
                // Os de valor fora da faixa sobem, como na tabela com o BR NET.
                .sort(([, a], [, b]) => Number(b.some(foraDaFaixa)) - Number(a.some(foraDaFaixa)))
                .map(([exame, parametros]) => (
                  <TableRow key={exame}>
                    <TableCell className="align-top font-medium whitespace-normal">{exame}</TableCell>
                    <TableCell className="align-top whitespace-normal">
                      <CelulaNormalidade
                        parametros={parametros}
                        carregando={false}
                        onLocalizar={
                          localizar?.onLocalizarValor ? (p) => localizar.onLocalizarValor?.(exame, p) : undefined
                        }
                        ativo={localizar?.ativo?.exame === exame ? localizar.ativo.parametro : null}
                        onCorrigir={corrigir}
                      />
                    </TableCell>
                  </TableRow>
                ))}
            </TableBody>
          </Table>
        </div>
      )}
    </div>
  )
}

function ComparacaoComBrnet({
  tabela,
  estado,
  localizar,
  corrigir,
}: {
  tabela: TabelaComparacaoItem[]
  estado: EstadoNormalidade
  localizar?: ExamesComparativoTableProps["localizar"]
  corrigir?: ExamesComparativoTableProps["corrigir"]
}) {
  const previstos = tabela.filter((item) => item.status !== "extra_no_ocr")
  const alem = tabela.filter((item) => item.status === "extra_no_ocr")
  const [alemAberto, setAlemAberto] = useState(false)
  const ativo = localizar?.ativo?.exame
  const [ativoAnterior, setAtivoAnterior] = useState(ativo)
  if (ativo !== ativoAnterior) {
    setAtivoAnterior(ativo)
    if (ativo && alem.some((item) => item.exame === ativo)) setAlemAberto(true)
  }

  const normalidade =
    estado.fase === "indisponivel"
      ? undefined
      : { carregando: estado.fase === "carregando", porExame: estado.fase === "pronta" ? estado.porExame : {} }
  const comPosicao =
    Object.keys(localizar?.porExame ?? {}).length > 0 ||
    (estado.fase === "pronta" && Object.values(estado.porExame).flat().some((p) => p.localizacao))

  return (
    <div>
      <h4 className={`font-semibold flex flex-wrap items-center gap-2 ${localizar && comPosicao ? "mb-1" : "mb-3"}`}>
        Exames previstos no BR NET
        <SeloForaDaFaixa estado={estado} />
      </h4>
      {localizar && comPosicao && (
        <p className="mb-3 flex items-center gap-2 text-xs text-muted-foreground">
          Clique no exame ou no valor lido para vê-lo no documento.
        </p>
      )}
      {previstos.length > 0 && (
        <div className="mb-4">
          <ExamesComparativoTable
            tabela={previstos}
            mostrarEvidencia
            normalidade={normalidade}
            localizar={localizar}
            corrigir={corrigir}
          />
        </div>
      )}
      {alem.length > 0 && (
        <details
          className="mb-6 rounded-lg border"
          open={alemAberto}
          onToggle={(e) => setAlemAberto(e.currentTarget.open)}
        >
          <summary className="cursor-pointer px-3 py-2 text-sm font-medium">
            Exames além do previsto no BR NET ({alem.length})
            <span className="block text-xs font-normal text-muted-foreground">
              Vieram no prontuário, mas não estão previstos no BR NET para este atendimento.
            </span>
          </summary>
          <div className="border-t px-1 pb-1">
            <ExamesComparativoTable
              tabela={alem}
              normalidade={normalidade}
              localizar={localizar}
              corrigir={corrigir}
              rotuloColunaExame="Exame no prontuário"
              rotuloExtra="Além do previsto"
            />
          </div>
        </details>
      )}
    </div>
  )
}
