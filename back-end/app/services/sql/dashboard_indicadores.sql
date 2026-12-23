-- Indicadores do dashboard (/v1/dashboard/indicadores).
--
-- Cópia de relatorio9.sql do repo prontuai-dados, a consulta que a análise usa
-- para gerar o painel. Mantida VERBATIM de propósito: qualquer divergência
-- entre o que a análise mede e o que a tela mostra vira discussão sobre número,
-- não sobre produto. Ao atualizar, copie o arquivo inteiro de novo.
--
-- Os blocos 'revisao' (tempo de revisão, datado por reviewed_at),
-- 'extracao_dia' e 'exames' (da aba "Onde atuar", removida) vêm junto e são
-- descartados no serviço — o dashboard não os consome. Podá-los aqui deixaria
-- a consulta mais rápida, ao custo de ela deixar de ser idêntica ao relatorio9.
--
-- Painel completo: utilizacao + acuracia + exames + extracao (datados por
-- created_at) e tempo de revisao (datado por reviewed_at, sob a chave
-- 'revisao'). Merge de relatorio6.sql + relatorio7.sql.

-- result_payload e TEXT, e uma unica linha invalida fazia o cast derrubar a
-- consulta INTEIRA ("invalid input syntax for type json") -- ou seja, o painel
-- todo, para sempre, por causa de um documento. O guarda abaixo faz a linha
-- torta virar NULL e so ela se perder.
--
-- Por que CASE e nao funcao: a consulta roda em transacao READ ONLY, onde
-- CREATE FUNCTION (mesmo em pg_temp) e recusado. E o CASE garante a ordem --
-- o cast so acontece no ramo verdadeiro, enquanto condicoes soltas no WHERE o
-- planejador pode reordenar.
--
-- `LIKE '{%'` e a convencao do resto do codigo e pega NULL, vazio e texto
-- legado; `pg_input_is_valid` pega tambem JSON truncado, e exige Postgres 16+
-- (producao roda 17, staging 16).

WITH lim AS (
    SELECT min(created_at) AS ini, max(created_at) AS fim FROM documents
),
gran AS (
    SELECT * FROM (VALUES ('semanal', 'week'),
                          ('mensal', 'month'),
                          ('trimestral', 'quarter')) AS g(gran, unidade)
),
grid AS (
    SELECT 'semanal' AS gran, 'week' AS unidade, g AS p
    FROM lim, generate_series(date_trunc('week', lim.ini),
                              date_trunc('week', lim.fim), interval '1 week') g
    UNION ALL
    SELECT 'mensal', 'month', g
    FROM lim, generate_series(date_trunc('month', lim.ini),
                              date_trunc('month', lim.fim), interval '1 month') g
    UNION ALL
    SELECT 'trimestral', 'quarter', g
    FROM lim, generate_series(date_trunc('quarter', lim.ini),
                              date_trunc('quarter', lim.fim), interval '3 months') g
),
-- revisao humana: quem de fato bateu o martelo
humano AS (
    SELECT DISTINCT ON (al.resource_id)
        al.resource_id AS document_id,
        COALESCE(al.metadata_json::jsonb ->> 'after_status', d.validation_status) AS humano_status,
        al.created_at AS humano_em
    FROM audit_logs al
    JOIN documents d ON d.id = al.resource_id
    WHERE al.resource = 'documents'
      AND (al.action = 'documents.update' OR al.action LIKE 'patch:/v1/documents/%')
      AND al.user_role IN ('ADMIN', 'CHECKER', 'MANAGER')
      AND al.status_code BETWEEN 200 AND 299
      AND COALESCE(al.metadata_json::jsonb ->> 'after_status', d.validation_status)
          IN ('validated', 'rejected')
    ORDER BY al.resource_id, al.created_at DESC, al.id DESC
),
-- decisao original da IA
ia AS (
    SELECT DISTINCT ON (resource_id)
        resource_id AS document_id,
        metadata_json::jsonb ->> 'validation_status' AS ia_status,
        created_at AS ia_em
    FROM audit_logs
    WHERE action = 'documents.processed'
      AND resource = 'documents'
      AND metadata_json::jsonb ->> 'validation_status' IN ('validated', 'pending', 'rejected')
    ORDER BY resource_id, created_at DESC, id DESC
),
-- Original cujo reenvio foi decidido por um revisor. Desde 06/11/2026 o reenvio
-- vai para a Checagem com a decisao da IA (app/services/reenvio_service.py), e o
-- revisor pode bater o martelo nele em vez de no original. Como o reenvio sai da
-- base logo abaixo, a revisao dele conta para o original: o pedido e analisado
-- uma vez, e o trabalho do revisor nao some do painel.
reenvio_revisado AS (
    SELECT DISTINCT r.reenvio_de AS document_id
    FROM documents r
    JOIN humano h ON h.document_id = r.id
    WHERE r.reenvio_de IS NOT NULL
),
-- base de utilizacao
doc AS (
    SELECT
        d.id, d.clinic_id, d.validation_status, d.created_at,
        (h.document_id IS NOT NULL OR rr.document_id IS NOT NULL) AS revisado,
        -- Coluna derivada do payload na gravação (`previsao_liberacao_do_payload`,
        -- migration 013). Ler dela em vez de converter o `result_payload` inteiro
        -- de cada documento para jsonb tirava ~20 s da consulta (STC-1341), e ela
        -- aceita também a data em ISO que três documentos de 2025 trazem.
        d.data_previsao_liberacao AS previsao,
        COALESCE(d.reviewed_at, d.updated_at)::date AS liberado_em
    FROM documents d
    LEFT JOIN humano h ON h.document_id = d.id
    LEFT JOIN reenvio_revisado rr ON rr.document_id = d.id
    -- Reenvio (migration 015) nao conta de novo: o original ja esta na base.
    -- Reenvio e o documento com `reenvio_de`, ligado a um anterior liberado ou
    -- ainda em revisao. O status 'reenvio' so existe nos gravados antes de
    -- 06/11/2026; desde entao o reenvio sai com a decisao da IA e so a coluna o
    -- marca. O complemento devolvido pelo botao "E um complemento" perde o
    -- `reenvio_de` e conta como envio proprio, como o documento corrigido
    -- depois de uma rejeicao.
    WHERE d.validation_status IS DISTINCT FROM 'reenvio'
      AND d.reenvio_de IS NULL
),
agg AS (
    SELECT
        gr.gran, gr.p,
        count(d.id)                                                        AS docs,
        count(*) FILTER (WHERE d.validation_status = 'validated')          AS validados,
        count(*) FILTER (WHERE d.validation_status = 'rejected')           AS rejeitados,
        count(*) FILTER (WHERE d.id IS NOT NULL
                           AND (d.validation_status = 'pending'
                             OR d.validation_status IS NULL))              AS pendentes,
        count(*) FILTER (WHERE d.revisado)                                 AS revisados,
        count(*) FILTER (WHERE d.validation_status = 'validated'
                           AND d.previsao IS NOT NULL
                           AND d.liberado_em < d.previsao)                 AS antecipada,
        count(*) FILTER (WHERE d.validation_status = 'validated'
                           AND d.previsao IS NOT NULL
                           AND d.liberado_em = d.previsao)                 AS em_dia,
        count(*) FILTER (WHERE d.validation_status = 'validated'
                           AND d.previsao IS NOT NULL
                           AND d.liberado_em > d.previsao)                 AS atrasada
    FROM grid gr
    LEFT JOIN doc d ON date_trunc(gr.unidade, d.created_at) = gr.p
    GROUP BY gr.gran, gr.p
),
clin AS (
    SELECT
        d.clinic_id, g.gran, date_trunc(g.unidade, d.created_at) AS p,
        count(*)                                                   AS docs,
        count(*) FILTER (WHERE d.revisado)                         AS revisados,
        count(*) FILTER (WHERE d.validation_status = 'validated')  AS validados
    FROM doc d CROSS JOIN gran g
    GROUP BY 1, 2, 3
),
-- base de acuracia: IA x humano, com classificacao do "jeitinho"
--
-- `DISTINCT ON (content_hash)` tira o reenvio: o mesmo arquivo mandado duas
-- vezes pela mesma clinica vira duas divergencias com a mesma causa, e a
-- segunda nao e um erro novo da IA. Mede-se pouco -- 1 caso em 50 na semana de
-- 05/10, zero em quatro das seis semanas olhadas --, mas o que entra e ruido
-- puro. Documento sem content_hash cai no proprio id e segue contando.
julgamento AS (
    SELECT DISTINCT ON (COALESCE(d.content_hash, d.id))
        d.created_at,
        ia.ia_status,
        h.humano_status,
        (motivo = '') AS sem_motivo,
        CASE
            -- Marcado no parecer do modal de feedback: a IA leu certo e a
            -- decisao mudou por algo fora do documento. Vem antes das
            -- palavras-chave e e a fonte daqui para a frente: o modal nao pede
            -- justificativa para aprovar, entao o `motivo` abaixo fica vazio
            -- justamente no lado onde o motivo externo e mais comum. As
            -- palavras-chave seguem valendo para o historico anterior ao modal.
            WHEN fb.motivo_externo IS NOT NULL THEN true
            -- humano aprovou apesar do apontamento da IA, por razao externa
            WHEN h.humano_status = 'validated' AND motivo ~ (
                    'outro sistema|outro lugar|outra plataforma|outro site|por fora|caepetox'
                 || '|autorizad|combinad|acordo|cliente pediu|pediu para liberar|liberar sem'
                 || '|sem o exame|sem o pesquisa|nao foi realiz|nao realiz|nao foi feito'
                 || '|duas vezes|duplicad|homologacao'
                 || '|clinica nao inseriu|clinica nao anexou|nao inseriu a guia|nao anexou a guia'
                 || '|outro ticket|nao esta na grade|fora da grade'
                 -- exame feito fora (toxicologico capilar no parceiro); revisores
                 -- escrevem "caeptox", nao "caepetox"
                 || '|parceir|caeptox|feito por laborat|realizado por laborat'
                 || '|nao se faz necessari|nao e necessari|nao exigid')
                THEN true
            -- humano rejeitou por pedido do cliente ou pendencia externa
            WHEN h.humano_status = 'rejected' AND motivo ~ (
                    'cliente pediu|cliente solicitou|cliente nao enviou|aguardando|combinad'
                 || '|^teste')
                THEN true
            -- o mesmo prontuario veio duas vezes: a IA leu certo, a outra copia
            -- foi analisada e esta saiu so por ser repetida
            WHEN dup.envio_duplicado THEN true
            ELSE false
        END AS jeitinho,
        (fb.motivo_externo IS NULL AND dup.envio_duplicado) AS envio_duplicado,
        -- O motivo externo como codigo, quando veio do modal; NULL no historico
        -- classificado por palavra-chave.
        fb.motivo_externo,
        motivo,
        ex.falta_exame_nomeado,
        ex.cita_exame_brnet,
        pa.estava AS parecer_estava,
        pa.nao_estava AS parecer_nao_estava,
        (pa.formal OR COALESCE(fb.document_issues && ARRAY[
            'ASO_INCOMPLETO', 'ASO_SEM_APTIDAO', 'ASO_DADO_ERRADO', 'ASO_SEM_REAPROVEITAMENTO',
            'PRONTUARIO_INCOMPLETO', 'ANEXOS_SEPARADOS', 'PACIENTE_TROCADO', 'DOC_ILEGIVEL'
        ]::varchar[], false)) AS parecer_formal,
        (pa.brnet OR COALESCE('BRNET_EXIGENCIA' = ANY(fb.document_issues), false)) AS parecer_brnet
    FROM ia
    JOIN humano h ON h.document_id = ia.document_id AND h.humano_em >= ia.ia_em
    JOIN documents d ON d.id = ia.document_id
    -- Parecer do modal de feedback, quando houver: no maximo um por documento
    -- (unique em document_id), entao o LEFT JOIN nao duplica linha.
    LEFT JOIN document_feedbacks fb ON fb.document_id = d.id
    CROSS JOIN LATERAL (
        SELECT lower(translate(
            btrim(COALESCE(CASE WHEN h.humano_status = 'validated' THEN d.approval_reason
                                ELSE d.rejection_reason END, '')),
            'ÁÀÂÃÉÊÍÓÔÕÚÜÇáàâãéêíóôõúüç', 'AAAAEEIOOOUUCaaaaeeiooouuc')) AS motivo
    ) mm
    -- Rejeitado SO por ser copia ("colocou duas vezes", ou "Duplicado" no modal,
    -- que escreve "Documento enviado em duplicidade."). Le o motivo, e nao o
    -- content_hash: o mesmo arquivo rejeitado por ASO rasurado e aprovado no
    -- reenvio e divergencia de verdade. Motivo que cita tambem um defeito fica
    -- de fora ("aso em duas paginas", "duas vezes e errado").
    CROSS JOIN LATERAL (
        SELECT (ia.ia_status = 'validated' AND h.humano_status = 'rejected'
                AND mm.motivo ~ '\mduas vezes\M|\mduplicidade\M|^coloc[a-z]+ dois[ .!]*$'
                AND mm.motivo !~ ('errad|falt|cortad|carimb|assin|ilegiv|incomplet|rasur'
                               || '|\mpaginas?\M|\mfolhas?\M|\mdatas?\M|outr[oa] (pessoa|paciente|colaborador)')
               ) AS envio_duplicado
    ) dup
    -- O revisor citou, pelo nome, um exame que o BRNET pediu?
    --
    -- Palavra-chave sozinha nao separa as duas coisas, porque "falta" quase
    -- sempre se refere a carimbo ou marcacao: medido no historico, reordenar o
    -- CASE por palavra-chave movia 69 linhas de regra_formal para exame
    -- faltante e 61 delas eram "falta marcacao de aptidao", "falta carimbo".
    -- O que separa e a PROXIMIDADE: a palavra de falta tem de vir nos 45
    -- caracteres anteriores ao nome do exame, e o trecho entre as duas nao pode
    -- trazer substantivo formal. Com isso migram 8 linhas, todas conferidas.
    CROSS JOIN LATERAL (
        SELECT
            EXISTS (
                SELECT 1 FROM unnest(d.exams_brnet) AS e
                CROSS JOIN LATERAL (
                    SELECT lower(translate(e,
                        'ÁÀÂÃÉÊÍÓÔÕÚÜÇáàâãéêíóôõúüç',
                        'AAAAEEIOOOUUCaaaaeeiooouuc')) AS en
                ) x
                CROSS JOIN LATERAL (
                    SELECT substring(mm.motivo
                                     from greatest(1, strpos(mm.motivo, x.en) - 45)
                                     for least(45, strpos(mm.motivo, x.en) - 1)) AS trecho
                ) w
                -- 6 caracteres descartam sigla curta, que casaria em qualquer lugar
                WHERE length(x.en) >= 6 AND strpos(mm.motivo, x.en) > 0
                  AND w.trecho ~ ('falta|faltand|faltou|ausente|nao consta|nao anexad'
                               || '|nao enviou|enviar|pendente')
                  AND regexp_replace(w.trecho,
                        '^.*(falta|faltand|faltou|ausente|nao consta|nao anexad'
                        || '|nao enviou|enviar|pendente)', '')
                      !~ '(carimbo|assinatu|assinal|marcac|aptid|rubrica|data)'
            ) AS falta_exame_nomeado,
            -- Nome de exame citado sem palavra de falta por perto. Sozinho nao
            -- decide nada; serve para a lista nua ("ggt (gama-gt) / glicemia de
            -- jejum"), que e justificativa de exame faltante escrita sem verbo.
            EXISTS (
                SELECT 1 FROM unnest(d.exams_brnet) AS e
                WHERE length(e) >= 6
                  AND mm.motivo LIKE '%' || lower(translate(e,
                        'ÁÀÂÃÉÊÍÓÔÕÚÜÇáàâãéêíóôõúüç',
                        'AAAAEEIOOOUUCaaaaeeiooouuc')) || '%'
            ) AS cita_exame_brnet
    ) ex
    -- O que o parecer do modal diz de cada exame. Na divergencia o revisor e
    -- obrigado a responder onde a IA errou, mas no "Errou" de uma liberacao o
    -- front nao grava texto: sem isto a linha caia em "sem_justificativa"
    -- justamente quando a causa foi dita, exame por exame.
    CROSS JOIN LATERAL (
        SELECT
            COALESCE(bool_or(i ->> 'categoria' IN ('FALTANTE_INCORRETO', 'SINONIMO_NAO_RECONHECIDO',
                                                   'EXAME_NAO_RECONHECIDO')), false) AS estava,
            COALESCE(bool_or(i ->> 'categoria' = 'ENCONTRADO_INCORRETO'), false) AS nao_estava,
            COALESCE(bool_or(i ->> 'categoria' IN ('EXAME_OUTRA_DATA', 'EXAME_ILEGIVEL',
                                                   'EXAME_SEM_ASSINATURA', 'EXAME_OUTRA_PESSOA')), false) AS formal,
            COALESCE(bool_or(i ->> 'categoria' = 'DADO_BRNET'), false) AS brnet
        FROM jsonb_array_elements(CASE WHEN jsonb_typeof(fb.issue_items) = 'array'
                                       THEN fb.issue_items ELSE '[]'::jsonb END) AS i
    ) pa
    -- Entre reenvios do mesmo arquivo fica o PRIMEIRO: e nele que a IA decidiu
    -- sem saber de nada, e e essa decisao que a acuracia mede.
    ORDER BY COALESCE(d.content_hash, d.id), d.created_at, d.id
),
-- Por que a divergencia aconteceu. So classifica o que conta contra a acuracia.
--
-- A classificacao explica a divergencia; nao decide se houve. Mexer aqui NAO
-- move a acuracia -- medido no historico inteiro, 90,75% antes e depois --, so
-- a distribuicao do grafico de causas.
--
-- "ok" NAO e matching_ia. O regex antigo tinha `^ok` e `completo`, e com isso
-- toda aprovacao escrita so como "ok" virava "IA nao reconheceu exame que
-- estava no PDF" -- uma causa que o revisor nunca afirmou. Sao 79 linhas no
-- historico, 8 das 10 da semana de 05/10. A divergencia e real; o que nao se
-- sabe e o motivo, e e isso que a linha passa a dizer.
--
-- O parecer do modal vem ANTES do texto, nos dois ramos: e o revisor dizendo a
-- causa exame por exame, e nao uma palavra-chave adivinhada. O texto segue
-- valendo para o historico anterior ao modal (19/10/2026) e para o parecer que
-- so marcou "outro problema".
motivado AS (
    SELECT
        j.*,
        CASE
            WHEN j.jeitinho THEN 'jeitinho'
            WHEN j.ia_status = 'rejected' THEN 'falha_tecnica'
            -- IA aprovou e o revisor derrubou
            WHEN j.ia_status = 'validated' AND j.humano_status = 'rejected' THEN
                CASE
                    WHEN j.parecer_nao_estava THEN 'exame_nao_detectado'
                    WHEN j.parecer_formal THEN 'regra_formal'
                    WHEN j.motivo = '' OR j.motivo ~ ('^(ok|okay|okei|correto|certo|tudo ok'
                                                   || '|tudo certo|prontuario (correto|ok|certo))[ .!]*$')
                        THEN 'sem_justificativa'
                    -- Antes de regra_formal: aqui o exame faltante foi dito com
                    -- todas as letras, e e o sinal mais acionavel dos dois.
                    WHEN j.falta_exame_nomeado THEN 'exame_nao_detectado'
                    WHEN j.motivo ~ ('cortad|ilegiv|carimbo|assinatura|assinal|aptid|marcac'
                                  || '|\minapto|\mapto\M'
                                  || '|invertid|ano errado|duas (pagina|via)|reaproveitament'
                                  || '|antigo|outr[oa] colaborador|outra pessoa|prontuario err'
                                  || '|sexo|observacao|incorret|rasurad|apagad|em branco'
                                  || '|incomplet|data '
                                  -- digitalizacao apagada, NR sem marcacao, duvida de
                                  -- leitura e documento exigido pela empresa (kit, ASO
                                  -- de outra empresa, enquadramento PCD no decreto)
                                  || '|digitaliz|nao entendi|marcar|\mnrs?\M'
                                  || '|\mkit\M|decreto|\maso (da|com)\M')
                        THEN 'regra_formal'
                    -- Parecer medico e documento exigido, nao exame; sem esta
                    -- linha "nao enviou o parecer" vira exame faltante.
                    WHEN j.motivo ~ 'parecer' THEN 'regra_formal'
                    WHEN j.motivo ~ ('falta|faltand|faltou|nao consta|ausente|nao anexad'
                                  || '|somente|apenas|nao enviou|enviar os exames')
                        THEN 'exame_nao_detectado'
                    -- Lista nua de exame, sem verbo. O teto de 80 caracteres e a
                    -- exclusao de duvida evitam pegar "acuidade visual para perto:
                    -- gostaria de uma verificacao, nao entendi o resultado".
                    WHEN j.cita_exame_brnet AND length(j.motivo) <= 80
                         AND j.motivo !~ 'duvida|nao entendi|verificacao|gostaria'
                        THEN 'exame_nao_detectado'
                    ELSE 'outro'
                END
            -- IA apontou falta e o revisor liberou
            WHEN j.ia_status = 'pending' AND j.humano_status = 'validated' THEN
                CASE
                    WHEN j.parecer_estava THEN 'matching_ia'
                    -- exigencia errada do BRNET: causa conhecida, fora das quatro
                    WHEN j.parecer_brnet THEN 'outro'
                    WHEN j.motivo = '' OR j.motivo ~ ('^(ok|okay|okei|correto|certo|tudo ok'
                                                   || '|tudo certo|prontuario (correto|ok|certo))[ .!]*$')
                        THEN 'sem_justificativa'
                    -- Radical, nao forma flexionada: o revisor escreve "nao
                    -- reconhece", "nao reconheu", "nao identifou", "nao identuificou",
                    -- "nomeclatura".
                    WHEN j.motivo ~ ('nao (reconhe|ident|leu|le |encontr|lê)|nomencla|nomecla'
                                  || '|consta|esta no|estao no|no pdf|no anexo|em anexo|anexado'
                                  || '|inclus|incluid|prontuario (completo|esta)|no prontuario'
                                  || '|est(a|ao) aqui|todos os exames|todos exames')
                        THEN 'matching_ia'
                    ELSE 'outro'
                END
            ELSE 'ok'
        END AS categoria
    FROM julgamento j
),
acc AS (
    SELECT
        gr.gran, gr.p,
        -- julgamento documental (aprovar x apontar exame faltante)
        count(*) FILTER (WHERE j.ia_status = 'validated' AND j.humano_status = 'validated') AS ok_aprovou,
        count(*) FILTER (WHERE j.ia_status = 'pending'   AND j.humano_status = 'rejected')  AS ok_rejeitou,
        count(*) FILTER (WHERE j.ia_status = 'validated' AND j.humano_status = 'rejected')  AS div_aprovou,
        count(*) FILTER (WHERE j.ia_status = 'validated' AND j.humano_status = 'rejected'
                           AND j.jeitinho)                                                  AS div_aprovou_jeitinho,
        count(*) FILTER (WHERE j.ia_status = 'pending'   AND j.humano_status = 'validated') AS div_rejeitou,
        count(*) FILTER (WHERE j.ia_status = 'pending'   AND j.humano_status = 'validated'
                           AND j.jeitinho)                                                  AS div_rejeitou_jeitinho,
        -- falhas tecnicas (fora do julgamento)
        count(*) FILTER (WHERE j.ia_status = 'rejected' AND j.humano_status = 'rejected')   AS falha_rejeitou,
        count(*) FILTER (WHERE j.ia_status = 'rejected' AND j.humano_status = 'validated')  AS falha_aprovou,
        count(*) FILTER (WHERE j.ia_status = 'rejected' AND j.humano_status = 'validated'
                           AND (j.jeitinho OR j.sem_motivo))                                AS falha_aprovou_ok,
        -- A IA parou porque o dado de fora nao batia (CNPJ de outra empresa,
        -- atendimento ainda fora do BRNET) e o revisor confirmou no parecer:
        -- nao e falha da IA. Ver MOTIVOS_EXTERNOS_DE_FALHA em app/models/feedback.py.
        count(*) FILTER (WHERE j.ia_status = 'rejected' AND j.humano_status = 'validated'
                           AND j.motivo_externo IN ('CNPJ_DIVERGENTE', 'ATENDIMENTO_NAO_REGISTRADO'))
                                                                                            AS falha_externa,
        -- Divergencias resolvidas por motivo externo, por codigo do parecer.
        -- `ext_envio_duplicado` e a rejeicao so por copia repetida, lida do motivo.
        -- `ext_sem_codigo` e o historico anterior ao modal, achado por palavra-chave.
        count(*) FILTER (WHERE j.envio_duplicado)                                           AS ext_envio_duplicado,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'EXAME_POR_FORA')          AS ext_exame_por_fora,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'GUIA_NAO_ANEXADA')        AS ext_guia_nao_anexada,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'CNPJ_DIVERGENTE')         AS ext_cnpj_divergente,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'ATENDIMENTO_NAO_REGISTRADO') AS ext_atendimento_nao_registrado,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'OUTRO_TICKET')            AS ext_outro_ticket,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'CLIENTE_AUTORIZOU')       AS ext_cliente_autorizou,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'EXAME_NAO_EXIGIDO')       AS ext_exame_nao_exigido,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo = 'OUTRO')                   AS ext_outro,
        count(*) FILTER (WHERE ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending' AND j.humano_status = 'validated'))
                           AND j.jeitinho AND j.motivo_externo IS NULL
                           AND NOT j.envio_duplicado)                                       AS ext_sem_codigo,

        -- por que a acuracia nao esta maior
        count(*) FILTER (WHERE j.categoria = 'exame_nao_detectado') AS mot_exame_nao_detectado,
        count(*) FILTER (WHERE j.categoria = 'regra_formal')        AS mot_regra_formal,
        count(*) FILTER (WHERE j.categoria = 'matching_ia')         AS mot_matching_ia,
        count(*) FILTER (WHERE j.categoria = 'sem_justificativa')   AS mot_sem_justificativa,
        count(*) FILTER (WHERE j.categoria = 'outro')               AS mot_outro,

        -- decisoes humanas sem justificativa registrada
        count(*) FILTER (WHERE j.sem_motivo)                                   AS sem_just_total,
        count(*) FILTER (WHERE j.sem_motivo AND j.humano_status = 'rejected')  AS sem_just_rejeicao,
        count(*) FILTER (WHERE j.sem_motivo AND j.humano_status = 'validated') AS sem_just_aprovacao,
        count(*) FILTER (WHERE j.sem_motivo
                           AND ((j.ia_status = 'validated' AND j.humano_status = 'rejected')
                             OR (j.ia_status = 'pending'   AND j.humano_status = 'validated')
                             OR (j.ia_status = 'rejected'  AND j.humano_status = 'validated')))
                                                                               AS sem_just_divergencia,
        count(j.ia_status)                                                     AS julgados
    FROM grid gr
    LEFT JOIN motivado j ON date_trunc(gr.unidade, j.created_at) = gr.p
    GROUP BY gr.gran, gr.p
)
SELECT jsonb_pretty(jsonb_build_object(

  'periodo', jsonb_build_object(
      'doc_mais_antigo',  (SELECT ini::date FROM lim),
      'doc_mais_recente', (SELECT fim::date FROM lim)),

  'totais', (SELECT jsonb_build_object(
        'enviados',   count(*),
        'revisados',  count(*) FILTER (WHERE revisado),
        'validados',  count(*) FILTER (WHERE validation_status = 'validated'),
        'rejeitados', count(*) FILTER (WHERE validation_status = 'rejected'),
        'pendentes',  count(*) FILTER (WHERE validation_status = 'pending'
                                          OR validation_status IS NULL)) FROM doc),

  -- serie de utilizacao
  'series', (SELECT jsonb_object_agg(gran, pts) FROM (
        SELECT gran, jsonb_agg(jsonb_build_object(
                   'chave',      to_char(p, 'YYYY-MM-DD'),
                   'docs',       docs,
                   'validados',  validados,
                   'rejeitados', rejeitados,
                   'pendentes',  pendentes,
                   'revisados',  revisados,
                   'antecipada', antecipada,
                   'em_dia',     em_dia,
                   'atrasada',   atrasada) ORDER BY p) AS pts
        FROM agg GROUP BY gran) s),

  -- serie de acuracia, nas mesmas chaves da serie de utilizacao
  'acuracia', (SELECT jsonb_object_agg(gran, pts) FROM (
        SELECT gran, jsonb_agg(jsonb_build_object(
                   'chave',                 to_char(p, 'YYYY-MM-DD'),
                   'ok_aprovou',            ok_aprovou,
                   'ok_rejeitou',           ok_rejeitou,
                   'div_aprovou',           div_aprovou,
                   'div_aprovou_jeitinho',  div_aprovou_jeitinho,
                   'div_rejeitou',          div_rejeitou,
                   'div_rejeitou_jeitinho', div_rejeitou_jeitinho,
                   'falha_rejeitou',        falha_rejeitou,
                   'falha_aprovou',         falha_aprovou,
                   'falha_aprovou_ok',      falha_aprovou_ok,
                   'falha_externa',         falha_externa,
                   'ext_exame_por_fora',    ext_exame_por_fora,
                   'ext_guia_nao_anexada',  ext_guia_nao_anexada,
                   'ext_cnpj_divergente',   ext_cnpj_divergente,
                   'ext_atendimento_nao_registrado', ext_atendimento_nao_registrado,
                   'ext_outro_ticket',      ext_outro_ticket,
                   'ext_cliente_autorizou', ext_cliente_autorizou,
                   'ext_exame_nao_exigido', ext_exame_nao_exigido,
                   'ext_outro',             ext_outro,
                   'ext_envio_duplicado',   ext_envio_duplicado,
                   'ext_sem_codigo',        ext_sem_codigo,
                   'mot_exame_nao_detectado', mot_exame_nao_detectado,
                   'mot_regra_formal',      mot_regra_formal,
                   'mot_matching_ia',       mot_matching_ia,
                   'mot_sem_justificativa', mot_sem_justificativa,
                   'mot_outro',             mot_outro,
                   'sem_just_total',        sem_just_total,
                   'sem_just_rejeicao',     sem_just_rejeicao,
                   'sem_just_aprovacao',    sem_just_aprovacao,
                   'sem_just_divergencia',  sem_just_divergencia,
                   'julgados',              julgados) ORDER BY p) AS pts
        FROM acc GROUP BY gran) s),

  -- Todas as clinicas com documento, sem corte. O corte por volume TOTAL
  -- escondia clinica que so aparece no periodo filtrado no dashboard (uma
  -- semana, um mes) e ainda fazia o "ver todas as N clinicas" da tela mentir.
  'clinicas', (SELECT jsonb_agg(x ORDER BY (x ->> 'docs')::int DESC) FROM (
        SELECT jsonb_build_object(
            'nome',      c.name,
            'usuarios',  (SELECT count(*) FROM users u WHERE u.clinic_id = c.id),
            'docs',      count(doc.id),
            'series',    (SELECT jsonb_object_agg(gran, pts) FROM (
                   SELECT cl.gran, jsonb_object_agg(
                              to_char(cl.p, 'YYYY-MM-DD'),
                              jsonb_build_object('docs', cl.docs,
                                                 'revisados', cl.revisados,
                                                 'validados', cl.validados)) AS pts
                   FROM clin cl WHERE cl.clinic_id = c.id
                   GROUP BY cl.gran) sc)) AS x
        FROM clinics c
        JOIN doc ON doc.clinic_id = c.id
        WHERE c.name NOT IN ('teste', 'testando', 'Clinica Default')
        GROUP BY c.id, c.name) t)
));
