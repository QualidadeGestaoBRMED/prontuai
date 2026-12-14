/**
 * Conduta Médica visível ou oculta (14/12/2026).
 *
 * Em produção a conduta sobe em shadow: a aprovação calcula a alteração e roda o ML, mas ninguém vê a Conduta Médica
 * (`/medico`, `/medico/enviar`), os Critérios de Aptidão (`/admin/criterios-aptidao`, e o `/admin/regras-conduta`
 * antigo, que redireciona para ele) nem a pergunta "Deseja encaminhar para análise médica?" da aprovação. Sem a
 * pergunta, a aprovação grava "Não": vai ao médico só o aprovado com alteração, que é o volume a medir.
 *
 * Oculto por padrão: só aparece com `NEXT_PUBLIC_CONDUTA_MEDICA=true` nas variáveis do ambiente da Vercel (staging).
 * Esquecer a variável em produção não expõe nada. Como é `NEXT_PUBLIC_`, entra no build: mudar exige novo deploy.
 * O back-end não muda: a contagem do shadow depende dele.
 */
export const CONDUTA_MEDICA_VISIVEL =
  (process.env.NEXT_PUBLIC_CONDUTA_MEDICA ?? "").trim().toLowerCase() === "true"

/** Páginas que somem com a Conduta Médica oculta (o middleware responde 404, antes do login). */
export const PAGINAS_DA_CONDUTA_MEDICA = ["/medico", "/admin/criterios-aptidao", "/admin/regras-conduta"]
