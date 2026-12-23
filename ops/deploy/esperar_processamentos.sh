#!/usr/bin/env bash
# Espera os documentos em processamento terminarem antes de trocar o back-end (STC-1252).
#
# O OCR roda em thread do proprio container: trocar a imagem no meio derruba o documento. Os workflows de deploy
# chamam este script no servidor entre o `pull` e o `up`, para a espera ficar o mais perto possivel da troca.
#
# Nunca impede o deploy: passado o teto, ou se o banco nao responder, ele segue. O que ficar pela metade e retomado
# no startup do container novo (app/services/retomada_envios.py).
#
# Uso: DB_CONTAINER=prontuai-db ./esperar_processamentos.sh
#   ESPERA_MAXIMA_S     teto da espera (padrao 600; o envio mais longo medido na staging levou 171 s)
#   ESPERA_INTERVALO_S  intervalo entre consultas (padrao 3)
set -uo pipefail

DB_CONTAINER="${DB_CONTAINER:?DB_CONTAINER e obrigatorio}"
ESPERA_MAXIMA_S="${ESPERA_MAXIMA_S:-600}"
ESPERA_INTERVALO_S="${ESPERA_INTERVALO_S:-3}"

# Sem atualizacao ha mais de 15 min o job esta travado (JOB_STALE_SECONDS do watchdog): esperar por ele nao adianta.
CONSULTA="SELECT count(*) FROM jobs WHERE status IN ('pending','in_progress')
          AND updated_at > (now() AT TIME ZONE 'utc') - interval '15 minutes'"

em_processamento() {
  # Credenciais lidas DENTRO do container, como no dump do deploy.
  timeout 20 docker exec -e CONSULTA="$CONSULTA" "$DB_CONTAINER" \
    sh -c 'psql -X -At -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$CONSULTA"' 2>/dev/null | tr -d '[:space:]'
}

inicio=$SECONDS
anterior=""
while :; do
  n="$(em_processamento)"
  passados=$((SECONDS - inicio))
  if ! [[ "$n" =~ ^[0-9]+$ ]]; then
    echo "AVISO: nao consegui contar os documentos em processamento; seguindo com o deploy." >&2
    exit 0
  fi
  if [ "$n" -eq 0 ]; then
    echo "Nenhum documento em processamento (${passados}s de espera). Seguindo com o deploy."
    exit 0
  fi
  if [ "$passados" -ge "$ESPERA_MAXIMA_S" ]; then
    echo "AVISO: ${n} documento(s) ainda em processamento apos ${passados}s; seguindo. Eles serao retomados." >&2
    exit 0
  fi
  # Uma linha quando o numero muda e outra a cada 30 s, para a conexao ssh nao ficar ociosa.
  if [ "$n" != "$anterior" ] || [ $((passados % 30)) -lt "$ESPERA_INTERVALO_S" ]; then
    echo "Esperando ${n} documento(s) em processamento (${passados}s de ate ${ESPERA_MAXIMA_S}s)..."
  fi
  anterior="$n"
  sleep "$ESPERA_INTERVALO_S"
done
