"""
Resultado dos laudos que não são de laboratório (audiometria, ECG, espirometria, RX, acuidade, EEG, teste ergométrico,
urina tipo 1, avaliações psicológica, psicossocial e odontológica) para a coluna "Normalidade" da Checagem.

O exame físico (clínico ocupacional) fica de fora: o leitor da ficha dá "normal" em 295 de 296 documentos de dezembro
(amostra de 18/12/2026) e a etiqueta "Normal" ali não diria nada ao revisor.

O laboratório tem valor e faixa (`normalidade_exames`); o laudo tem conclusão escrita. A leitura é a mesma da tela do
médico e da conduta: os leitores `conduta/leitores/qual_*.py`, sobre as features do documento montadas sem LLM
(`features_do_documento(usar_llm=False)`, como a fila do médico). Nada aqui muda as features nem o que vai ao ml-exams.

Cada exame de laudo vira um item como o do laboratório (`exame` + `parametros`), com um parâmetro "Conclusão do laudo"
(`chave` = `laudo_<exame>`): `situacao` normal | alterado | sem_resultado, `valor_texto` com o achado quando alterado
(o mesmo texto dos Pontos de atenção do médico) e `detalhe` com os valores que o leitor já tira do laudo (FC e
intervalos do ECG, Snellen por olho, METs...). Esses valores são informativos: não têm faixa e não decidem a situação.
Não há correção pelo revisor aqui (a rota de correções só aceita parâmetro de laboratório).

A conclusão leva ao PDF como o valor do laboratório: a partir do início do laudo do exame (o mesmo do clique na
linha, `localizacao._localizar_exames`), a linha que diz o que a conclusão diz (`_conclusao_no_pdf`); sem ela, o
próprio início do laudo. No normal, a frase achada é o valor ("Limiares auditivos dentro dos padrões da
normalidade"); no alterado, o valor segue o achado e a frase vai no `detalhe` ("No laudo: ...").

Na audiometria entram também os limiares de via aérea de cada orelha (`limiares_audiometria`), quando o laudo traz a
tabela: alterado com algum limiar acima de 25 dB, com a posição no PDF para o clique levar até a tabela.
"""
from __future__ import annotations

import logging
import re
import unicodedata
from typing import Any, Iterable, Optional

from app.services import layout_ocr, limiares_audiometria as la, normalidade_exames as ne
from app.services.conduta.leitores import qual_audiometria
from app.services.conduta.leitores.qual_acuidade import CORTE_PIOR_OLHO

logger = logging.getLogger(__name__)

# Exame de laudo → nome na tela. Os exames de `conduta_sugerida._EXAMES_DE_LAUDO` (a tela do médico), sem o exame
# físico e com o senso cromático dentro da acuidade (o Ishihara sai do mesmo laudo).
EXAMES = {
    "audiometria": "Audiometria", "ecg": "Eletrocardiograma", "rx_torax": "RX de tórax", "rx_coluna": "RX de coluna",
    "espirometria": "Espirometria", "acuidade_visual": "Acuidade visual", "eeg": "Eletroencefalograma",
    "teste_ergometrico": "Teste ergométrico", "urina": "Urina tipo 1",
    "avaliacao_psicologica": "Avaliação psicológica", "avaliacao_psicossocial": "Avaliação psicossocial",
    "avaliacao_odontologica": "Avaliação odontológica",
}
# Grupo do nome do exame (`montar_features.EXAMES`) → exame de laudo.
_DO_GRUPO = {"urina_tipo1": "urina"}

# Coluna da conclusão de cada exame nas features.
_COLUNA = {
    "audiometria": "audiometria__conclusao", "ecg": "ecg__conclusao", "rx_torax": "rx_torax__conclusao",
    "rx_coluna": "rx_coluna__conclusao", "espirometria": "espirometria__conclusao",
    "acuidade_visual": "acuidade_visual__conclusao", "eeg": "eeg__conclusao",
    "teste_ergometrico": "teste_ergometrico__conclusao",
    "avaliacao_psicologica": "avaliacao_psicologica__resultado",
    "avaliacao_psicossocial": "avaliacao_psicossocial__resultado",
    "avaliacao_odontologica": "avaliacao_odontologica__resultado",
}
_URINA = (("proteina", "proteína"), ("glicose", "glicose"), ("sangue", "sangue"), ("leucocitos", "leucócitos"),
          ("nitrito", "nitrito"))

_NORMAL = {"normal", "favoravel", "apto"}
# Alterado para a tela. É o da fila do médico (`alteracao.QUALITATIVOS`) mais as conclusões com ressalva, que o
# revisor precisa ver na Checagem mesmo sem levar o documento ao médico sozinhas.
_ALTERADO = {"alterado", "isquemia", "arritmia", "ineficaz", "alterado_outro", "desfavoravel", "inapto",
             "apto_com_restricao", "favoravel_com_ressalva"}
# Conclusão que existe mas não se lê (marca perdida, sem frase de conclusão).
_SEM_CONCLUSAO = {"sem_conclusao", "ilegivel"}

_TEXTO = {
    "favoravel_com_ressalva": "favorável com ressalva", "desfavoravel": "desfavorável", "inapto": "inapto",
    "apto_com_restricao": "apto com restrição", "isquemia": "isquemia", "arritmia": "arritmia",
    "ineficaz": "teste ineficaz", "alterado_outro": "alterado",
}
_RITMO = {"sinusal": "ritmo sinusal"}
_CORRECAO = {"com_correcao": "com correção", "sem_correcao": "sem correção", "com": "com correção",
             "sem": "sem correção"}
_PADRAO = {"obstrutivo": "distúrbio obstrutivo", "restritivo": "distúrbio restritivo", "misto": "distúrbio misto"}
_RESPOSTA_PA = {"normal": "resposta pressórica normal", "hipertensiva": "resposta pressórica hipertensiva",
                "hipotensiva": "resposta pressórica hipotensiva"}

LAUDO_NAO_ACHADO = "Laudo não encontrado no PDF"
SEM_CONCLUSAO = "Laudo sem conclusão legível no PDF"
CONCLUSAO_ESCRITA = "Conclusão escrita no laudo"


def _num(v: Any) -> Optional[str]:
    """72.0 → "72"; 0.4 → "0,4"."""
    if not isinstance(v, (int, float)) or v != v:
        return None
    return f"{v:.1f}".rstrip("0").rstrip(".").replace(".", ",")


def _texto(v: Any) -> Optional[str]:
    """Valor de texto das features; vazio e "nao_informado" não dizem nada."""
    return v if isinstance(v, str) and v and v != "nao_informado" else None


def exames_de_laudo(nome: str) -> list[str]:
    """Os exames de laudo que o nome do exame (BRNET ou OCR) é. Exame com parâmetro de laboratório fica de fora: o
    valor dele já sai em `normalidade_exames` (o Romberg, por exemplo)."""
    from app.services.conduta.leitores import montar_features as _mf

    if not isinstance(nome, str) or not nome.strip() or ne.parametros_do_exame(nome):
        return []
    grupos = _mf._grupos([nome])
    return [k for k in EXAMES if k in grupos or any(_DO_GRUPO.get(g) == k for g in grupos)]


def _detalhe(exame: str, f: dict) -> list[str]:
    """Os valores que o leitor já tira do laudo, para a linha de baixo da célula."""
    partes: list[str] = []
    if exame == "ecg":
        if (r := _texto(f.get("ecg__ritmo"))):
            partes.append(_RITMO.get(r, r.replace("_", " ")))
        if (fc := _num(f.get("ecg__fc"))):
            partes.append(f"FC {fc} bpm")
        for col, nome in (("pr_ms", "PR"), ("qrs_ms", "QRS"), ("qtc_ms", "QTc")):
            if (v := _num(f.get(f"ecg__{col}"))):
                partes.append(f"{nome} {v} ms")
    elif exame == "acuidade_visual":
        for lado, nome in (("od", "OD"), ("oe", "OE")):
            if (v := _num(f.get(f"acuidade_visual__{lado}"))):
                partes.append(f"{nome} 20/{v}")
        if (c := _texto(f.get("acuidade_visual__correcao"))):
            partes.append(_CORRECAO.get(c, c.replace("_", " ")))
        olhos = [v for lado in ("od", "oe") if (v := _num(f.get(f"acuidade_visual__{lado}")))]
        if f.get("acuidade_visual__conclusao") == "alterado" and olhos and max(map(float, olhos)) > CORTE_PIOR_OLHO:
            partes.append(f"Protocolo BR MED: normal até 20/{CORTE_PIOR_OLHO}")
    elif exame == "espirometria":
        if (p := _texto(f.get("espirometria__padrao"))) and p != "normal":
            partes.append(_PADRAO.get(p, p.replace("_", " ")))
        if (g := _texto(f.get("espirometria__grau"))):
            partes.append(f"grau {g.replace('_', ' ')}")
    elif exame == "teste_ergometrico":
        if (m := _num(f.get("teste_ergometrico__mets"))):
            partes.append(f"{m} METs")
        if (r := _texto(f.get("teste_ergometrico__resposta_pressorica"))):
            partes.append(_RESPOSTA_PA.get(r, r))
    elif exame == "eeg":
        if (t := _texto(f.get("eeg__tipo"))) and t != "normal":
            partes.append(t.replace("_", " "))
    return partes


# Avaliação psicológica e psicossocial: o BRNET pede uma e a clínica anexa o laudo da outra (253 documentos de
# 15/11 a 15/12/2026). Pedida só uma, o resultado do laudo da outra vale para ela, com aviso no detalhe.
_PAR_PSICO = {"avaliacao_psicologica": "avaliacao_psicossocial", "avaliacao_psicossocial": "avaliacao_psicologica"}
# Avaliações com conclusão favorável e desfavorável no laudo pedido: sem decisão, mas o laudo existe, e o "Apto" da outra
# não vale por ele ("Não recomendado" saía como normal; 22/12/2026).
_PSICO_EM_CONFLITO = "_psico_em_conflito"


def _coluna_lida(exame: str, f: dict, pedidos: Iterable[str] = ()) -> tuple[Any, Optional[str]]:
    """(valor da conclusão, exame do laudo que o deu quando não é o próprio)."""
    v = f.get(_COLUNA[exame])
    par = _PAR_PSICO.get(exame)
    # Só quando o leitor não achou o laudo do pedido ("ausente", ou "sem_resultado": listado e sem laudo lido); o
    # resultado da outra também tem que ter sido lido.
    vazios = (None, "ausente", "sem_resultado")
    if (v in vazios and par and par not in pedidos and exame not in f.get(_PSICO_EM_CONFLITO, ())
            and f.get(_COLUNA[par]) not in vazios):
        return f.get(_COLUNA[par]), par
    return v, None


def _situacao(exame: str, f: dict, pedidos: Iterable[str] = ()) -> tuple[str, Optional[str]]:
    """(situação da tela, texto do achado). `sem_resultado` quando o laudo não foi achado ou não tem conclusão."""
    if exame == "urina":
        valores = {k: f.get(f"urina__{k}") for k, _ in _URINA}
        alterados = [nome for k, nome in _URINA if valores[k] == "alterado"]
        if alterados:
            return "alterado", ", ".join(alterados)
        return ("normal", None) if any(v == "normal" for v in valores.values()) else ("sem_resultado", None)
    v, _ = _coluna_lida(exame, f, pedidos)
    if exame == "rx_torax" and f.get("rx_torax__oit") == "alterado":
        v = "alterado"
    if v in _NORMAL:
        return "normal", None
    if v in _ALTERADO:
        return "alterado", _TEXTO.get(v)
    return "sem_resultado", None


_ORELHA = {"OD": "Orelha direita", "OE": "Orelha esquerda"}

# Linha da conclusão no laudo, pela situação lida. Opções de formulário ("( ) Normal ( ) Alterado"), faixa de
# referência ("Normal: 50 a 100 bpm") e legenda de grau ("normal até 25 dB") não são a conclusão.
# "Dentro da empresa" (questionário da Holos, 18/12/2026) não é frase de normal.
_FRASE_NORMAL = re.compile(r"DENTRO D[OA]S? (?:LIMITES?|PADR|PARAMETR|NORMA|VALORES|FAIXA|ESPERAD|REFERENCI)|\bNORMA(?:L|IS)\b|NORMALIDADE|SEM ALTERA|NAO (?:HA|APRESENTA) ALTERA|FAVORAVEL"
                           r"|\bAPTO\b|RECOMENDAD|RITMO SINUSAL|LIMITES ACEITAVEIS|NADA DIGNO|SEM ACHADOS")
_FRASE_ALTERADO = re.compile(r"PERDA|ALTERA|DISTURBIO|OBSTRU|RESTRI|BLOQUEIO|REPOLARIZ|BRADICARD|TAQUICARD|ARRITM"
                             r"|EXTRASSIST|OSTEOF|DISCOPAT|ESCOLIO|INAPTO|DESFAVOR|RESSALVA|FORA D[OA]S?|SUGESTIV|ISQUEM"
                             r"|REDUCAO D[OE]S? ESPACO|\bPAIR\b|DISACUSIA|HIPOACUSIA|ANORMA|OPACIDADE|REBAIXAMENTO|ENTALHE|INSUFICIEN")
_NAO_CONCLUSAO = re.compile(r"[\(\[]\s*[\)\]]|NORMAL\s*[:=]?\s*(?:DE |ATE |<|>)?\d|\d+ ?(?:A|-|ATE) ?\d+ ?(?:DB|BPM|MS)\b"
                            r"|ATE \d+ ?DB|\?$|\bAPTO ?/ ?FIT\b|\bINAPTO ?/ ?UNFIT\b|MEATO")
# "Não recomendado" traz "recomendado", que é frase de normal: a célula mostrava o contrário do laudo (22/12/2026).
_DESFAVORAVEL = re.compile(r"\bNAO (?:(?:ESTA|FOI|E|SE ENCONTRA|ENCONTRA-SE|CONSIDERADO) )?(?:RECOMENDAD|APT[OA]\b|FAVORAV|INDICAD)")
# Pergunta da anamnese audiológica ("Há quanto tempo vem sentindo perda auditiva:"): não é a conclusão.
_PERGUNTA_ANAMNESE = re.compile(r"^(?:HA|A) QUANTO TEMPO\b")
# A frase forte do normal vem antes de "limites aceitáveis" e de "apto"; no alterado, o negado não é achado.
_NORMAL_FORTE = re.compile(r"DENTRO D[OA]S? (?:LIMITES?|PADR|PARAMETR|NORMA|VALORES|FAIXA|ESPERAD|REFERENCI)|NORMALIDADE|SEM ALTERA|\bNORMA(?:L|IS)\b")
_NEGADO = re.compile(r"\b(?:SEM|NAO|AUSENCIA DE|NEGA)\b[^.;:]{0,40}")
# Rótulo de conclusão abrindo a linha ("Conclusão:", "Descrição:", "1. Parecer"). No meio da frase não vale: o aviso
# "uma espirometria alterado ou normal não excluem diagnósticos" passava por conclusão (18/12/2026).
_ROTULO_CONCLUSAO = re.compile(r"^(?:\d+\W*)?(?:CONCLUS|PARECER|IMPRESS|DIAGNOSTICO\b|(DESCRICAO|ANALISE|RESULTADO))")
# Aviso padrão de fim de laudo ("Importante: o laudo deve ser analisado pelo médico assistente…"): nunca é a
# conclusão, e o bloco "Importante" encerra a busca.
_AVISO_PADRAO = re.compile(r"MEDICO ASSISTENTE|DEVE SER ANALISAD|SOBERAN|NAO EXCLU|NEM SEMPRE REFLETE")
_FIM_DO_LAUDO = re.compile(r"^(?:IMPORTANTE|OBSERVACOES? IMPORTANTES?)\b")
LINHAS_DO_LAUDO = 120
MAX_TRECHO = 90
MAX_TITULO = 60
# Resposta de formulário embaixo do rótulo ("Radiografia normal:" / "X Sim").
# Resposta de pergunta de formulário nas linhas de baixo: "X" / "Sim", "(X) SIM (finalizar a leitura) ( ) NÃO (passe
# p/ a seção 2)", "( )SIM (complete 2B e 2C) (X)NÃO". A instrução entre parênteses e a linha "Comentário:" não contam;
# outra palavra encerra a resposta.
_RX_PERGUNTA_OIT = re.compile(r"\bALGUMA ANORMALIDADE\b")
_INSTRUCAO_DA_OPCAO = re.compile(r"\((?:FINALIZ|PASSE|COMPLETE)[^)]*\)?")
_LINHA_COMENTARIO = re.compile(r"^\W*COMENTARIOS?\W*$")
_SO_OPCOES = re.compile(r"^(?:[\W\s]|SIM|NAO|X)*$")
# A caixa vem antes da opção quando há caixa ou X antes da primeira opção ("( ) SIM (X) NÃO", "X / SIM / NÃO"). Sem
# nada antes, só vale a marca que fecha o texto depois de uma opção só ("Sim X"): o X entre "SIM" e "NÃO" pode ser
# da caixa vazia do SIM que o OCR não viu ou da do NÃO.
_MARCA_ANTES = re.compile(r"(?:[\(\[]\s*X\s*[\)\]]?|(?<![A-Z])X)\s*(SIM|NAO)\b")
_CAIXA_ANTES = re.compile(r"^[^A-Z]*[\(\[]|^[^A-Z]*\bX\b")
_MARCA_NO_FIM = re.compile(r"^\W*(SIM|NAO)\W*X\W*$")


def _resposta_do_formulario(linhas: list, i: int) -> tuple[Optional[str], list]:
    """("Sim"/"Não", linhas lidas) da pergunta na linha i; (None, []) sem exatamente uma opção marcada."""
    partes, usadas = [], []
    for linha in linhas[i + 1:i + 6]:
        t = _normalizar(linha.texto.strip().lstrip("#* "))
        if _LINHA_COMENTARIO.match(t) and not partes:
            continue
        t = _INSTRUCAO_DA_OPCAO.sub(" ", t)
        if not _SO_OPCOES.match(t):
            break
        partes.append(t)
        usadas.append(linha)
    texto = " ".join(partes)
    if _CAIXA_ANTES.match(texto):
        marcadas = {m.group(1) for m in _MARCA_ANTES.finditer(texto)}
    else:
        marcadas = {m.group(1) for m in _MARCA_NO_FIM.finditer(texto)}
    if len(marcadas) != 1:
        return None, []
    return ("Sim" if marcadas == {"SIM"} else "Não"), usadas
# Formulário: "(X) DENTRO DOS PADRÕES DA NORMALIDADE ( ) ALTERAÇÃO DA VISÃO". A linha tem opção vazia, mas a marcada
# com X é a conclusão; só ela é lida (18/12/2026).
_OPCAO_VAZIA = re.compile(r"[\(\[]\s*[\)\]]")
_OPCAO_MARCADA = re.compile(r"[\(\[]\s*[Xx]\s*[\)\]]\s*([^\(\[]+)")


def _opcao_marcada(texto: str) -> Optional[str]:
    """Numa linha de opções de formulário, o texto da opção marcada com X; None sem opção vazia ou sem marcada."""
    if not _OPCAO_VAZIA.search(texto):
        return None
    m = _OPCAO_MARCADA.search(texto)
    return m.group(1).strip() if m else None


# A célula mostra a opção marcada sem a marca (21/12/2026): "(X) EXAME NORMAL" → "Exame Normal". A marca vem no começo
# do trecho ou depois do rótulo ("Conclusão: (X) Exame Normal"); "X )" é o "(X)" com o parêntese perdido pelo OCR.
_MARCA_NA_CELULA = re.compile(r"^(?P<rotulo>[^()\[\]:]{0,40}:\s*)?(?:[\(\[]\s*[Xx]\s*[\)\]]|[Xx]\s*[\)\]])\s*")
_MINUSCULAS = {"a", "o", "as", "os", "ao", "aos", "à", "às", "de", "da", "do", "das", "dos", "e", "em", "na", "no",
               "nas", "nos", "com", "sem", "para", "por", "pelo", "pela"}


def _texto_da_celula(trecho: str) -> str:
    """O trecho como a célula mostra: a opção marcada sem a marca e sem o rótulo antes dela ("Conclusão: (X) EXAME
    NORMAL" → "Exame Normal"; a célula já é a conclusão do laudo). Opção curta (até 4 palavras) sai padronizada:
    inicial maiúscula em cada palavra, menos as ligações, e sem o ponto final ("(X )Exame normal." → "Exame Normal",
    "(X) DENTRO DOS PADRÕES DA NORMALIDADE" → "Dentro dos Padrões da Normalidade"). Frase mais longa fica como está
    escrita, só em caixa normal se vier toda em maiúsculas. Sigla (com ponto, número ou de até duas letras: "A.O.",
    "OD") fica como está. Sem marca de formulário, ou com resposta Sim/Não, o trecho não muda."""
    m = _MARCA_NA_CELULA.match(trecho)
    resto = trecho[m.end():].strip() if m else ""
    # Resposta "Sim"/"Não" (folha OIT) só diz algo junto da pergunta: fica como está.
    if not resto or re.match(r"(?i)(?:sim|n[ãa]o)\b", resto):
        return trecho
    curta = len(resto.split()) <= 4
    if curta and not re.search(r"\.\w+\.$", resto):
        resto = resto.rstrip(" .;")
    letras = [c for c in resto if c.isalpha()]
    if curta or (letras and all(c.isupper() for c in letras)):
        palavras = []
        for k, p in enumerate(resto.split()):
            if any(c.isdigit() or c == "." for c in p) or (len(p) <= 2 and p.isupper() and p.lower() not in _MINUSCULAS):
                palavras.append(p)
            elif k and p.lower() in _MINUSCULAS:
                palavras.append(p.lower())
            else:
                palavras.append(p[:1].upper() + p[1:].lower())
        resto = " ".join(palavras)
    return resto


def _normalizar(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", t).strip()


def _inicios(ocorrencias: list[dict], linhas: list, paginas_lista: set[int]) -> list[int]:
    """Índices (em `linhas`) das ocorrências do exame fora das páginas de lista (ASO, voucher), na ordem da
    localização: a primeira é onde o laudo começa. Só na lista, o laudo não está no PDF."""
    achados = []
    for oc in ocorrencias or []:
        if oc.get("pagina") in paginas_lista:
            continue
        caixa = (oc.get("caixas") or [None])[0]
        i = next((i for i, l in enumerate(linhas)
                  if l.pagina == oc.get("pagina") and layout_ocr.caixa_json(l.caixa) == caixa), None)
        if i is not None and i not in achados:
            achados.append(i)
    return achados


def _inicio(ocorrencias: list[dict], linhas: list, paginas_lista: set[int]) -> Optional[int]:
    return next(iter(_inicios(ocorrencias, linhas, paginas_lista)), None)


def _titulo_de_outro_exame(texto: str, exame: str) -> bool:
    """Linha curta que é o título do laudo de outro exame ("Radiografia da coluna lombossacra"): o laudo deste acabou.
    "Laudo de Coluna lombo sacra" não diz que é RX; vale também lido como "RX de coluna lombo sacra"."""
    # Pergunta de questionário ("Você já fez audiometria?") não é título.
    if not 0 < len(texto) <= MAX_TITULO or texto.rstrip().endswith("?"):
        return False
    nomes = [texto]
    m = re.match(r"LAUDO D[AEO]S? (.+)", texto)
    if m:
        nomes.append(f"RX {m.group(1)}")
    return any(e != exame for nome in nomes for e in exames_de_laudo(nome))


def _buscar(situacao: str, exame: str, i0: int, linhas: list, inicios: Iterable[int],
            limite: int = LINHAS_DO_LAUDO, so_texto: bool = False) -> list[tuple]:
    """As linhas candidatas a conclusão a partir de `i0`: (nível do rótulo, fraca, índice), o menor vence."""
    frase = _FRASE_ALTERADO if situacao == "alterado" else _FRASE_NORMAL
    candidatas = []
    forte_em = fraco_em = None
    fim = min((i for i in inicios if i > i0), default=len(linhas))
    # `so_texto`: só linha com texto conta no limite (ver `_conclusao_no_pdf`).
    com_texto = 0
    for i in range(i0, min(len(linhas), fim if so_texto else i0 + limite, fim)):
        l = linhas[i]
        com_texto += bool(re.search(r"[A-Za-zÀ-ú]{2}", l.texto))
        if so_texto and com_texto > limite:
            break
        if l.pagina > linhas[i0].pagina + 1:
            break
        t = _normalizar(l.texto).lstrip("-*#•. ")
        if _FIM_DO_LAUDO.match(t) or (i > i0 + 1 and _titulo_de_outro_exame(t, exame)):
            break
        if _AVISO_PADRAO.search(t) or _PERGUNTA_ANAMNESE.match(t):
            continue
        # "O ritmo sinusal;" é do eletrocardiograma: na página seguinte, virava a conclusão da psicológica (22/12/2026).
        if "RITMO SINUSAL" in t and exame not in ("ecg", "teste_ergometrico"):
            continue
        # As perguntas da folha OIT são do RX de tórax, também quando ela vem depois do laudo de coluna.
        if exame != "rx_torax" and _RX_PERGUNTA_OIT.search(t):
            continue
        m = _ROTULO_CONCLUSAO.match(t)
        if m and m.group(1):
            fraco_em = i
        elif m:
            forte_em = i
        # 0: perto de "Conclusão/Parecer/Impressão/Diagnóstico"; 1: perto de "Descrição/Análise/Resultado"; 2: solta.
        # "5 Diagnóstico" / "Resultado:" / "(X) Dentro dos padrões": o "Resultado" não rebaixa o "Diagnóstico".
        perto = lambda em: em is not None and i - em <= 3
        nivel = 0 if perto(forte_em) else (1 if perto(fraco_em) else 2)
        marcada = _opcao_marcada(t)
        if marcada is not None:
            t = marcada
        alvo = _NEGADO.sub(" ", t) if situacao == "alterado" else t
        desfavoravel = bool(_DESFAVORAVEL.search(t))
        achou = situacao == "alterado" if desfavoravel else frase.search(alvo)
        if achou and not _NAO_CONCLUSAO.search(t):
            fraca = situacao == "normal" and not _NORMAL_FORTE.search(t)
            candidatas.append((nivel, fraca, i))
            if nivel == 0 and not fraca or len(candidatas) >= 8:
                break
    return candidatas


def _topo_do_laudo(i0: int, exame: str, linhas: list, outros: Iterable[int]) -> int:
    """A primeira linha da página de `i0` que ainda é do laudo dele: depois do início ou do título de outro exame."""
    topo = i0
    while topo > 0 and linhas[topo - 1].pagina == linhas[i0].pagina:
        topo -= 1
    outros = set(outros)
    for j in range(topo, i0):
        if j in outros or _titulo_de_outro_exame(_normalizar(linhas[j].texto).lstrip("-*#•. "), exame):
            topo = j + 1
    return topo


# "LIMA E SENA, no momento está NORMAL a exercer a função" (21/12/2026): a linha do parecer começa no fim do nome do
# avaliado, que não vai para a célula. Só o nome em maiúsculas antes da vírgula sai; o resto do parecer fica como está
# ("concluímos que o analisado encontra-se...", que a tela já mostra encurtado).
# Também o nome em caixa mista, com ou sem vírgula, depois do rótulo e do tratamento ("Síntese: O Sr. Fulano de Tal, se
# encontra APTO", "Fulano de Tal está apto", "o avaliado Fulano de Tal encontra-se"): na medição de 21/12/2026 ~50
# pareceres mostravam o nome. Frase sem nome antes do verbo ("conclui-se que o candidato encontra-se") fica inteira.
_NOME_CAIXA_MISTA = r"[A-ZÀ-Ý][a-zà-ÿ'-]+(?:\s+(?:d[aoe]s?\s+|e\s+)?[A-ZÀ-Ý][a-zà-ÿ'-]+)+"
_RX_NOME_NO_INICIO = re.compile(
    r"^(?:[A-ZÀ-Ý][A-Za-zÀ-ÿ ]{0,25}:\s*)?(?:Conclu(?:[íi]mos|i-se) que\s+)?"
    r"(?:[OoAa]\s+(?:\(a\)\s+)?(?:(?:avaliad|candidat|analisad|examinand|colaborador)\w*(?:\s*\(a\))?,?\s+)?)?"
    r"(?:Sr[aª]?\.?\s+)?"
    rf"(?:[A-ZÀ-Ý][A-ZÀ-Ý .'-]{{2,60}},|{_NOME_CAIXA_MISTA},?)\s*"
    r"(?=(?i:no momento|atualmente|est[áa]|encontra-se|se encontra|apresenta-se|foi considerad|tem sido)\b)")


# Palavra do parecer no lugar do nome: "Conclusão Final Apto encontra-se em condições" não tem nome a tirar, e cortar
# levava o "Apto" junto (revisão do PR #176, 21/12/2026).
_RX_PARECER_NO_SUJEITO = re.compile(r"(?i)\b(?:in)?apt[oa]s?\b|favor[áa]vel|normal|parecer|conclus|resultado|avalia[çc]|psicol"
                                    r"|laudo|recomend|indicad|restri")


def _sem_sujeito(trecho: str) -> str:
    m = _RX_NOME_NO_INICIO.match(trecho)
    if not m:
        return trecho
    # O rótulo antes dos dois-pontos ("Parecer: Fulano está apto") pode ter essas palavras; o sujeito, não.
    if _RX_PARECER_NO_SUJEITO.search(trecho[:m.end()].rsplit(":", 1)[-1]):
        return trecho
    resto = trecho[m.end():]
    return resto[:1].upper() + resto[1:]


_RX_SNELLEN = re.compile(r"(?<!\d)20\s?/\s?(\d{2,3})(?![\d/])")
_RX_SNELLEN_SEM_MARCA = re.compile(r"[(\[]\s*[)\]]\s*20\s?/\s?\d{2,3}")


def _linha_da_medida(i0: int, linhas: list, paginas_lista: set[int]):
    """A linha com o 20/xx pior que o corte do protocolo, na página mais perto de `i0`. Opção sem marca não conta."""
    achadas = [(abs(l.pagina - linhas[i0].pagina), l.pagina < linhas[i0].pagina, i) for i, l in enumerate(linhas)
               if l.pagina not in paginas_lista
               and any(CORTE_PIOR_OLHO < int(v) <= 400 for v in _RX_SNELLEN.findall(_RX_SNELLEN_SEM_MARCA.sub(" ", l.texto)))]
    return linhas[min(achadas)[2]] if achadas else None


def _conclusao_no_pdf(situacao: str, ocorrencias: list[dict], linhas: list, paginas_lista: set[int],
                      inicios: Iterable[int] = (), exame: str = "") -> tuple[Optional[dict], Optional[str]]:
    """(localização, trecho): a linha da conclusão a partir do início do laudo, ou o início dele quando nenhuma linha
    diz o que a leitura diz. Sem início achado, (None, None).

    Vale primeiro a linha com rótulo de conclusão ou até 3 linhas depois dele ("Conclusão:" / "Traçado dentro dos
    limites da normalidade"), e "Conclusão/Parecer/Impressão/Diagnóstico" antes de "Descrição/Análise/Resultado"; no
    normal, a frase forte ("dentro da normalidade") antes da fraca ("Apto", "limites aceitáveis"). No alterado, o
    trecho só volta perto do rótulo: solto, pegava pedaço de frase negada quebrada em duas linhas ("Ausência de" /
    "nódulos ou outras alterações focais"), e o clique leva só à linha.

    A busca para no início do laudo de outro exame (`inicios`, ou uma linha que é o título dele) e no bloco
    "Importante". Sem frase a partir da primeira ocorrência do exame, tenta as seguintes e, sem nenhuma, o trecho da
    página acima delas (a Salud tem a conclusão da audiometria acima do "LOGOAUDIOMETRIA", e o clique caía no "Exame
    normal" da acuidade da página seguinte; 18/12/2026). Uma clínica usa o mesmo
    cabeçalho "Folha de leitura radiológica" na folha OIT e no laudo de coluna, e a localização cai no de coluna: o
    RX de tórax pegava o "Eixo lombar normal" dele, e a folha OIT sem frase pegava o aviso "Importante" da
    espirometria seguinte (18/12/2026)."""
    starts = _inicios(ocorrencias, linhas, paginas_lista) if linhas and situacao in ("normal", "alterado") else []
    if not starts:
        i0 = _inicio(ocorrencias, linhas, paginas_lista) if linhas else None
        return (None, None) if i0 is None else (
            {"pagina": linhas[i0].pagina, "caixas": [layout_ocr.caixa_json(linhas[i0].caixa)]}, None)
    # A primeira ocorrência com frase vale. Uma seguinte, na mesma página, só ganha perto de "Conclusão/Diagnóstico"
    # ("Diagnóstico audiológico" contra a legenda "Obstrução parcial" da otoscopia, quando o laudo tem o nome do
    # exame em vários pontos); em outra página pode ser outro documento (o ASO, o "Apto para trabalho").
    candidatas: list[tuple] = []
    for i0 in starts:
        achadas = _buscar(situacao, exame, i0, linhas, inicios)
        if not candidatas:
            candidatas = achadas
        elif (achadas and min(achadas)[0] == 0 < min(candidatas)[0]
              and linhas[min(achadas)[2]].pagina == linhas[min(candidatas)[2]].pagina):
            candidatas = achadas
        if candidatas and min(candidatas)[0] == 0:
            break
    if not candidatas and exame == "audiometria":
        # A grade do audiograma (eixo, frequências, limiares) são centenas de números soltos, e a conclusão na página
        # seguinte ficava além das linhas do laudo (Cisviver, 21/12/2026): conta só linha com texto. Só na audiometria
        # e sem frase achada: no RX e na espirometria a busca mais longa pegava a legenda da OIT e a página seguinte.
        for i0 in starts:
            candidatas = _buscar(situacao, exame, i0, linhas, inicios, so_texto=True)
            if candidatas:
                break
    if not candidatas:
        # Sem frase daí para baixo: o nome achado pode estar no pé do laudo ("LOGOAUDIOMETRIA*" embaixo do
        # "Diagnóstico audiológico" da Salud). Busca do topo da página até ele, depois do laudo de outro exame.
        outros = [i for i in inicios if i not in starts]
        for i0 in starts:
            topo = _topo_do_laudo(i0, exame, linhas, outros)
            # Até o nome, sem o limite de linhas: a página do audiograma tem ~150 linhas de grade antes do laudo.
            candidatas = [c for c in _buscar(situacao, exame, topo, linhas, outros + [i0 + 1], limite=len(linhas))
                          if c[2] < i0]
            if candidatas:
                break
    if not candidatas and exame == "audiometria":
        # A conclusão numa folha sem título, longe da grade ("OE: Perda auditiva em 6 e 8Khz", Cisviver, 22/12/2026): o
        # clique parava no título da grade, 12 páginas antes.
        for i, l in enumerate(linhas):
            if l.pagina not in paginas_lista and qual_audiometria.eh_folha_sem_titulo(l.texto):
                candidatas = _buscar(situacao, exame, i, linhas, inicios)
                if candidatas:
                    break
    if exame == "acuidade_visual" and situacao == "alterado" and (not candidatas or min(candidatas)[0] == 2):
        # Alterado pela medida (pior que 20/40), sem conclusão rotulada que o diga: a frase solta era de outro laudo
        # ("Distúrbio ventilatório"), e o clique vai para a medida, na página mais perto do início do laudo.
        medida = _linha_da_medida(starts[0], linhas, paginas_lista)
        if medida is not None:
            return {"pagina": medida.pagina, "caixas": [layout_ocr.caixa_json(medida.caixa)]}, None
    if not candidatas:
        i0 = starts[0]
        return {"pagina": linhas[i0].pagina, "caixas": [layout_ocr.caixa_json(linhas[i0].caixa)]}, None
    nivel, _, i = min(candidatas)
    escolhida = linhas[i]
    loc = {"pagina": escolhida.pagina, "caixas": [layout_ocr.caixa_json(escolhida.caixa)]}
    if nivel == 2 and situacao == "alterado":
        return loc, None
    trecho = re.sub(r"\s+", " ", escolhida.texto).strip().lstrip("#* ").strip()
    marcada = _opcao_marcada(trecho)
    if marcada:
        trecho = f"(X) {marcada}"
    # Rótulo de formulário ("Radiografia normal:" / "X Sim" na folha OIT, "Avaliação normal:" / "(X) SIM ( ) NÃO"
    # na acuidade): junta só a resposta marcada das linhas de baixo ("Radiografia normal: Sim"). Sem resposta legível,
    # a pergunta sozinha não diz nada: a célula fica sem trecho e o clique continua na linha (lote da staging,
    # 21/12/2026).
    # A pergunta 2A/3A da OIT quebrada em duas linhas ("ALGUMA ANORMALIDADE DE PARÊNQUIMA" / "CONSISTENTE COM
    # PNEUMOCONIOSE:"): a primeira sozinha virava o texto da célula de um RX normal.
    if (_RX_PERGUNTA_OIT.search(_normalizar(trecho)) and not trecho.endswith(":") and i + 1 < len(linhas)
            and linhas[i + 1].texto.strip().endswith(":")):
        i += 1
        trecho = f"{trecho} {linhas[i].texto.strip().lstrip('#* ').strip()}"
        loc["caixas"].append(layout_ocr.caixa_json(linhas[i].caixa))
    # Também a pergunta da folha OIT sem os dois-pontos: "ALGUMA ANORMALIDADE PLEURAL" era o texto de um RX normal.
    if trecho.endswith(":") or (_RX_PERGUNTA_OIT.search(_normalizar(trecho))
                                and not re.search(r"\b(?:SIM|NAO)\b", _normalizar(trecho))):
        resposta_lida, usadas = _resposta_do_formulario(linhas, i)
        if resposta_lida is None:
            return loc, None
        loc["caixas"].extend(layout_ocr.caixa_json(l.caixa) for l in usadas)
        trecho = f"{trecho} {resposta_lida}"
    return loc, (trecho[:MAX_TRECHO].rstrip() + "…") if len(trecho) > MAX_TRECHO else trecho


def _db(valores: list[tuple[Optional[float], int]]) -> str:
    """[(4, 50), (6, 60)] → "4 kHz 50, 6 kHz 60 dB"; sem frequência, "50, 60 dB"."""
    return ", ".join(f"{la.texto_frequencia(k)} {v}" if k is not None else str(v) for k, v in valores) + " dB"


def _localizacao(indices: list[int], por_indice: dict) -> Optional[dict]:
    """Página e caixas das linhas dos limiares; None sem layout ou com a tabela em duas páginas."""
    linhas = [por_indice.get(i) for i in dict.fromkeys(indices)]
    if not linhas or any(l is None for l in linhas) or len({l.pagina for l in linhas}) != 1:
        return None
    return {"pagina": linhas[0].pagina, "caixas": [layout_ocr.caixa_json(l.caixa) for l in linhas]}


def _limiares(tabelas: list, por_indice: dict) -> list[dict[str, Any]]:
    """Um parâmetro por orelha: o que passa de 25 dB (ou o pior, quando nada passa) e, embaixo, a tabela inteira."""
    parametros = []
    for n, t in enumerate(tabelas, start=1):
        freqs = t.frequencias or [None] * len(t.valores)
        todos = list(zip(freqs, t.valores))
        texto = _db(t.acima()) if t.alterado else f"até {t.pior} dB"
        detalhe = "Via aérea: " + _db(todos)
        if t.frequencias is None:
            detalhe += " (frequência de cada valor não identificada)"
        parametros.append({
            "chave": f"laudo_limiares_{(t.lado or str(n)).lower()}",
            "nome": f"Limiares {_ORELHA[t.lado].lower()}" if t.lado else f"Limiares (tabela {n})",
            "unidade": "", "valor": None, "valor_texto": texto, "referencia": "",
            "situacao": "alterado" if t.alterado else "normal",
            "localizacao": _localizacao(t.linhas, por_indice), "detalhe": detalhe,
        })
    return parametros


def _parametros(exame: str, f: dict, laudo_medico: dict[str, dict], ocorrencias: Optional[list[dict]] = None,
                linhas: Optional[list] = None, paginas_lista: Optional[set[int]] = None,
                inicios: Iterable[int] = (), pedidos: Iterable[str] = ()) -> list[dict[str, Any]]:
    situacao, achado = _situacao(exame, f, pedidos)
    detalhe = _detalhe(exame, f)
    if exame in _PAR_PSICO and (do_par := _coluna_lida(exame, f, pedidos)[1]):
        detalhe.append(f"Lido no laudo de {EXAMES[do_par].lower()}")
    texto = None
    if situacao == "alterado":
        # O texto dos Pontos de atenção do médico ("perda neurossensorial, grau leve, orelha direita").
        do_medico = laudo_medico.get(exame)
        texto = (do_medico or {}).get("texto") or achado
        # O genérico do médico não vence o achado que a conclusão dá (urina: "proteína, leucócitos"; odonto: "inapto").
        if texto in ("alterado", "conclusão alterada"):
            texto = achado
        if do_medico and do_medico.get("aviso"):
            detalhe.append(do_medico["aviso"])
    elif situacao == "sem_resultado":
        v = f.get(_COLUNA.get(exame, ""))
        detalhe = [SEM_CONCLUSAO if v in _SEM_CONCLUSAO else LAUDO_NAO_ACHADO]
    localizacao, trecho = _conclusao_no_pdf(situacao, ocorrencias or [], linhas or [], paginas_lista or set(), inicios,
                                            exame)
    if trecho and situacao == "normal":
        # O valor do laudo normal é a frase dele, que leva ao PDF como o número do laboratório.
        texto = _texto_da_celula(
            _sem_sujeito(trecho) if exame in ("avaliacao_psicologica", "avaliacao_psicossocial") else trecho)
    elif trecho and situacao == "alterado":
        detalhe = [f"No laudo: \u201c{_texto_da_celula(trecho)}\u201d", *detalhe]
    parametros = [{
        "chave": f"laudo_{exame}", "nome": "Conclusão do laudo", "unidade": "", "valor": None,
        "valor_texto": texto, "referencia": "", "situacao": situacao, "localizacao": localizacao,
        "detalhe": "; ".join(detalhe) if detalhe else CONCLUSAO_ESCRITA,
    }]
    # Ishihara: sai do laudo de acuidade.
    if exame == "acuidade_visual" and f.get("senso_cromatico__conclusao") in ("normal", "alterado"):
        erros = _num(f.get("senso_cromatico__erros"))
        parametros.append({
            "chave": "laudo_senso_cromatico", "nome": "Senso cromático", "unidade": "", "valor": None,
            "valor_texto": None, "referencia": "", "situacao": f["senso_cromatico__conclusao"], "localizacao": None,
            "detalhe": f"{erros} erros nas pranchas" if erros else CONCLUSAO_ESCRITA,
        })
    return parametros


# A 1B do RX OIT lida na imagem do PDF no processamento (marca_oit_imagem, 21/12/2026): o OCR perdeu a caixa
# marcada. O aviso diz ao revisor de onde veio a leitura.
MARCA_OIT_NA_IMAGEM = "Marca da 1B lida na imagem do PDF"


def _oit_pela_imagem(markdown: str, layout: Optional[dict], f: dict) -> bool:
    from app.services import marca_oit_imagem
    from app.services.conduta.leitores import qual_rx
    marca = marca_oit_imagem.resultado(layout)
    return bool(marca) and f.get("rx_torax__oit") == marca and qual_rx.ler(markdown).get("rx_torax_oit") == "ilegivel"


def avaliar(markdown: str, exames: Iterable[str], exames_ocr: Optional[list[str]] = None,
            exames_brnet: Optional[list[str]] = None, data_documento: Optional[str] = None,
            layout: Optional[dict] = None, correcoes: Optional[dict] = None,
            ocorrencias: Optional[dict[str, list[dict]]] = None,
            paginas_lista: Optional[set[int]] = None) -> list[dict[str, Any]]:
    """Um item por exame de laudo em `exames` (os encontrados da Comparação Detalhada ou, sem ela, os do PDF), na
    ordem deles. Cada exame de laudo aparece uma vez, no primeiro nome que o traz. `ocorrencias`: onde cada exame
    aparece no PDF, como o clique na linha (`localizacao._localizar_exames`), e as páginas de lista; sem elas, a
    conclusão não leva ao PDF."""
    alvos: list[tuple[str, str]] = []
    vistos: set[str] = set()
    for nome in exames or []:
        for exame in exames_de_laudo(nome):
            if exame not in vistos:
                vistos.add(exame)
                alvos.append((nome, exame))
    if not alvos or not (markdown or "").strip():
        return []
    from app.services.conduta import conduta_sugerida as _cs

    f = _cs.features_do_documento(markdown, data_documento, exames_ocr, exames_brnet, usar_llm=False,
                                  layout=layout, correcoes=correcoes)
    laudo_medico = {a["chave"]: a for a in _cs.alteracoes_laudo(f, exames_ocr, exames_brnet)}
    if vistos & _PAR_PSICO.keys():
        from app.services.conduta.leitores import qual_psico

        f = {**f, _PSICO_EM_CONFLITO: {e for e in vistos & _PAR_PSICO.keys()
                                       if qual_psico.em_conflito(markdown, e.removeprefix("avaliacao_"))}}
    linhas = layout_ocr.alinhar(markdown, layout) if layout else None
    por_indice = {l.linha_markdown: l for l in linhas or []}
    # Onde começa o laudo de cada exame do documento (laboratório também): a busca da conclusão para no próximo.
    inicios = sorted({i for oc in (ocorrencias or {}).values()
                      if (i := _inicio(oc, linhas or [], paginas_lista or set())) is not None})
    itens: list[dict[str, Any]] = []
    for nome, exame in alvos:
        parametros = _parametros(exame, f, laudo_medico, (ocorrencias or {}).get(nome), linhas, paginas_lista,
                                 inicios, vistos)
        if exame == "audiometria":
            parametros += _limiares(la.ler(markdown, linhas), por_indice)
        if exame == "rx_torax" and _oit_pela_imagem(markdown, layout, f):
            p = parametros[0]
            p["detalhe"] = (MARCA_OIT_NA_IMAGEM if p["detalhe"] == CONCLUSAO_ESCRITA
                            else f"{p['detalhe']}; {MARCA_OIT_NA_IMAGEM}")
        if itens and itens[-1]["exame"] == nome:
            itens[-1]["parametros"].extend(parametros)
        else:
            itens.append({"exame": nome, "parametros": parametros})
    return itens
