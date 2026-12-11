"use client"

import { useEffect, useState } from "react"
import { API_ENDPOINTS } from "@/lib/config"
import { authFetch } from "@/lib/auth-fetch"

/**
 * A sugestão de conduta do ML para o documento aberto no modal da Checagem (11/12/2026).
 *
 * A lista da Checagem não se atualiza sozinha, e o ML responde uns 15 s depois do envio: quem abria o documento
 * com a lista carregada antes da resposta via o "Aprovar" simples, mesmo com o documento já liberado. Aqui o modal
 * confere no back-end ao abrir e, enquanto o ML não respondeu, pergunta de novo a cada poucos segundos.
 *
 * `liberado_pelo_ml` nulo no back-end = conduta ainda não calculada. Só espera por documento enviado há pouco:
 * documento antigo sem conduta (enviado antes do ML no envio) não vai ganhar uma, e não fica "calculando" à toa.
 */
export type SugestaoDoMl = {
  /** `undefined` enquanto não há resposta do back-end: vale o que veio da lista. */
  liberado?: boolean
  calculando: boolean
}

const INTERVALO_MS = 4_000
const ESPERA_MAXIMA_MS = 3 * 60_000
/** Enviado há mais que isto e sem conduta: o ML não vai responder (documento de antes do ML no envio). */
const ENVIO_RECENTE_MS = 10 * 60_000

export function useSugestaoDoMl(documentId: string | null, pendente: boolean, enviadoEm?: Date): SugestaoDoMl {
  const [estado, setEstado] = useState<{ id: string | null } & SugestaoDoMl>({ id: null, calculando: false })
  const enviadoMs = enviadoEm?.getTime()

  useEffect(() => {
    if (!documentId || !pendente) return
    let cancelado = false
    let timer: ReturnType<typeof setTimeout> | null = null
    const inicio = Date.now()
    const recente = enviadoMs !== undefined && Date.now() - enviadoMs < ENVIO_RECENTE_MS

    const consultar = async () => {
      let liberado: boolean | null | undefined
      try {
        const resposta = await authFetch(`${API_ENDPOINTS.DOCUMENTS}/${documentId}`)
        if (resposta.ok) {
          const doc = (await resposta.json()) as { liberado_pelo_ml?: boolean | null }
          liberado = doc.liberado_pelo_ml
        }
      } catch {
        // Falhou a consulta: tenta de novo no próximo intervalo, como se o ML ainda não tivesse respondido.
      }
      if (cancelado) return
      if (liberado !== null && liberado !== undefined) {
        setEstado({ id: documentId, liberado, calculando: false })
        return
      }
      const esperar = recente && Date.now() - inicio < ESPERA_MAXIMA_MS
      setEstado({ id: documentId, liberado: undefined, calculando: esperar })
      if (esperar) timer = setTimeout(consultar, INTERVALO_MS)
    }

    void consultar()
    return () => {
      cancelado = true
      if (timer) clearTimeout(timer)
    }
  }, [documentId, pendente, enviadoMs])

  // Resposta de outro documento (o modal trocou pelas setas) não vale para este.
  if (!documentId || !pendente || estado.id !== documentId) return { calculando: false }
  return { liberado: estado.liberado, calculando: estado.calculando }
}
