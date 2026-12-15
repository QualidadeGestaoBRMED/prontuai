"use client"

import { useEffect, useState } from "react"
import { authFetch } from "@/lib/auth-fetch"
import { API_ENDPOINTS } from "@/lib/config"
import type { RegraNoPedido } from "./documento-medico"

/** `undefined` enquanto carrega; `null` se a rota falhou (a coluna conta só o laboratório). */
export type RegrasDaPagina = Record<string, RegraNoPedido[] | null | undefined>

/**
 * As regras que dispararam na sugestão guardada de cada documento da página, com as `chaves` que cada uma lê, para a
 * coluna "Pontos de atenção" bater com o modal (STC-1260). A rota só lê o que está guardado: não chama o modelo. Uma
 * chamada por documento e só para quem ainda não foi lido, como `useNormalidadesDaPagina`.
 */
export function useRegrasDaPagina(ids: string[]): RegrasDaPagina {
  const [lidas, setLidas] = useState<RegrasDaPagina>({})
  const chave = ids.join(",")

  useEffect(() => {
    const faltam = chave ? chave.split(",").filter((id) => !(id in lidas)) : []
    if (!faltam.length) return
    setLidas((l) => ({ ...l, ...Object.fromEntries(faltam.map((id) => [id, undefined])) }))
    faltam.forEach((id) => {
      authFetch(API_ENDPOINTS.DOCUMENT_CONDUTA_REGRAS(id))
        .then(async (resposta) => {
          if (!resposta.ok) throw new Error(String(resposta.status))
          const dados: { regras?: RegraNoPedido[] } = await resposta.json()
          setLidas((l) => ({ ...l, [id]: Array.isArray(dados.regras) ? dados.regras : [] }))
        })
        .catch(() => {
          setLidas((l) => ({ ...l, [id]: null }))
        })
    })
    // Como em useNormalidadesDaPagina: só a troca de página dispara a busca, e nada é cancelado.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chave])

  return lidas
}
