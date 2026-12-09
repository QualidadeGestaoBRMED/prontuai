"use client"

import { useEffect, useState } from "react"
import { authFetch } from "@/lib/auth-fetch"
import { API_ENDPOINTS } from "@/lib/config"
import type { NormalidadeDocumento } from "@/types/normalidade"
import type { LeituraMedico } from "./documento-medico"

/**
 * As leituras que a lista já trouxe, para o modal abrir sem pedir de novo (a rota calcula na hora, ~0,5 s). Vale
 * enquanto a página está aberta, como as próprias leituras da lista, que o refresh não repete.
 */
const jaLidas = new Map<string, LeituraMedico | null>()

/** A leitura que a lista já trouxe; `undefined` se ainda não chegou. */
export function normalidadeJaLida(id: string): LeituraMedico | null | undefined {
  return jaLidas.get(id)
}

/** `undefined` enquanto carrega; `null` se a rota falhou ou está desligada. */
export type NormalidadesDaPagina = Record<string, LeituraMedico | null | undefined>

/**
 * A leitura de normalidade de cada documento da página, para a coluna "Pontos
 * de atenção" bater com o modal. Uma chamada por documento (a página tem 10) e
 * só para quem ainda não foi lido: o refresh da lista não repete as chamadas.
 */
export function useNormalidadesDaPagina(ids: string[]): NormalidadesDaPagina {
  const [lidas, setLidas] = useState<NormalidadesDaPagina>({})
  const chave = ids.join(",")

  useEffect(() => {
    const faltam = chave ? chave.split(",").filter((id) => !(id in lidas)) : []
    if (!faltam.length) return
    setLidas((l) => ({ ...l, ...Object.fromEntries(faltam.map((id) => [id, undefined])) }))
    faltam.forEach((id) => {
      authFetch(API_ENDPOINTS.DOCUMENT_NORMALIDADE(id))
        .then(async (resposta) => {
          if (!resposta.ok) throw new Error(String(resposta.status))
          const dados: NormalidadeDocumento = await resposta.json()
          const leitura: LeituraMedico | null = dados.habilitada
            ? {
                porExame: Object.fromEntries(dados.itens.map((item) => [item.exame, item.parametros])),
                encontrados: dados.faltantes_encontrados ?? [],
              }
            : null
          jaLidas.set(id, leitura)
          setLidas((l) => ({ ...l, [id]: leitura }))
        })
        .catch(() => {
          setLidas((l) => ({ ...l, [id]: null }))
        })
    })
    // Sem cancelar na troca de página: a resposta que chegar depois ainda vale
    // para quando o documento voltar à tela, e cancelar deixaria o id marcado
    // como "carregando" para sempre.
    // `lidas` fica de fora de propósito: só a troca de página dispara a busca.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [chave])

  return lidas
}
