"""RAG: busca os trechos das políticas e monta o prompt que o modelo vai responder.

A rota depende só de `Retriever`. A implementação real embeda a pergunta e busca no
pgvector; nos testes entra a `FakeRetriever`, que devolve trechos fixos.
"""

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Literal, Protocol

from pydantic import BaseModel, Field

from copiloto.contradicoes import contradicoes
from copiloto.embeddings import EmbeddingProvider
from copiloto.extracao import ExtracaoCaso, extrair
from copiloto.llm import (
    ChamadaFerramenta,
    ChatProvider,
    ChatResult,
    Ferramenta,
    LLMOutputError,
    somar_uso,
)
from copiloto.pii import mascarar
from copiloto.prompts import FATOS_INSTRUCAO, REESCRITA_SYSTEM, SUGESTAO_SYSTEM
from copiloto.regras import Decisao, data_br, decidir
from copiloto.store import SearchResult, connect, get_documents, search, search_hybrid

DEFAULT_K = 3

logger = logging.getLogger(__name__)


class SugestaoModelo(BaseModel):
    """O que o modelo tem que devolver. Vira JSON Schema e vai junto na chamada.

    As descrições dos campos também vão no schema: são instruções que o modelo lê.
    """

    resposta_cliente: str = Field(
        description=(
            "Texto pronto para o atendente enviar ao cliente, com as citações [n]. "
            "Sem título, sem aspas e sem notas para o atendente."
        )
    )
    confirmar_antes: list[str] = Field(
        description=(
            "O que o atendente precisa checar antes de enviar, uma frase curta por item, "
            "com citação [n] quando vier de um trecho. Lista vazia se não houver nada."
        )
    )


class Retriever(Protocol):
    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]: ...

    def similaridade_maxima(self, query: str) -> float:
        """Similaridade de cosseno do trecho mais parecido (só embeddings, sem RRF)."""
        ...


def documentos_mais_relevantes(
    results: Sequence[SearchResult], n: int
) -> tuple[list[str], dict[str, float]]:
    """Os n documentos com maior soma de score dos trechos achados, e essa soma.

    Somar em vez de pegar só o primeiro trecho: uma política que aparece com dois
    trechos medianos (Anuidade e Estorno de tarifa) é mais provável que uma com um só
    trecho no topo. Na medição com "primeiro trecho", a POL-CART-006 ficava de fora
    da pergunta sobre anuidade. Empate fica com quem apareceu antes.
    """
    somas: dict[str, float] = {}
    for r in results:
        somas[r.doc_id] = somas.get(r.doc_id, 0.0) + r.score
    ids = sorted(somas, key=lambda d: somas[d], reverse=True)[:n]
    return ids, {d: somas[d] for d in ids}


@dataclass
class PgRetriever:
    embedder: EmbeddingProvider
    database_url: str
    embed_model: str
    busca: Literal["vetorial", "hibrida"] = "vetorial"
    peso_texto: float = 1.0
    # Parent document retrieval: os k trechos só escolhem as políticas, e o modelo
    # recebe as `documentos` políticas mais relevantes inteiras. 0 = só os trechos.
    documentos: int = 0

    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]:
        vector = self.embedder.embed_query(query)
        # Uma conexão por pergunta é simples e serve por enquanto; pool fica para depois.
        with connect(self.database_url) as conn:
            if self.busca == "hibrida":
                trechos = search_hybrid(
                    conn, query, vector, self.embed_model, k, peso_texto=self.peso_texto
                )
            else:
                trechos = search(conn, vector, self.embed_model, k)
            if not self.documentos:
                return trechos
            ids, scores = documentos_mais_relevantes(trechos, self.documentos)
            return get_documents(conn, ids, self.embed_model, scores)

    def similaridade_maxima(self, query: str) -> float:
        # A nota da híbrida é RRF (só posição), não serve de limiar: aqui vai o cosseno.
        with connect(self.database_url) as conn:
            melhores = search(conn, self.embedder.embed_query(query), self.embed_model, 1)
        return melhores[0].score if melhores else 0.0


@dataclass
class FakeRetriever:
    results: list[SearchResult]

    def retrieve(self, query: str, k: int = DEFAULT_K) -> list[SearchResult]:
        return self.results[:k]

    def similaridade_maxima(self, query: str) -> float:
        return max((r.score for r in self.results), default=0.0)


def format_context(results: Sequence[SearchResult]) -> str:
    """Numera os trechos ([1], [2], ...) para o modelo poder citar cada um pelo número."""
    if not results:
        return "(nenhum trecho encontrado)"
    blocos = [
        f"[{n}] {r.doc_id} > {r.section}\n{r.content}" for n, r in enumerate(results, start=1)
    ]
    return "\n\n".join(blocos)


def formatar_fatos(decisoes: Sequence[Decisao], hoje: date) -> str:
    """Bloco <fatos_decididos> para o prompt; vazio se nenhuma regra se aplicou."""
    if not decisoes:
        return ""
    linhas = []
    for d in decisoes:
        linha = f"- {d.politica} > {d.regra}: {d.resultado}. {d.motivo}"
        if d.perguntar:
            linha += f" Perguntar ao cliente: {d.perguntar}"
        linhas.append(linha)
    instrucao = FATOS_INSTRUCAO.format(hoje=data_br(hoje))
    return f"<fatos_decididos>\n{instrucao}\n" + "\n".join(linhas) + "\n</fatos_decididos>"


def build_user_prompt(
    mensagem_cliente: str, results: Sequence[SearchResult], fatos: str = ""
) -> str:
    # Trechos primeiro e a mensagem por último: o modelo lê o material antes da tarefa.
    # As tags separam o que é documento do que é texto do cliente. Os fatos decididos
    # pelas regras, quando há, ficam entre os dois.
    fatos = f"{fatos}\n\n" if fatos else ""
    return (
        f"<trechos>\n{format_context(results)}\n</trechos>\n\n"
        f"{fatos}"
        f"<mensagem_cliente>\n{mensagem_cliente}\n</mensagem_cliente>"
    )


_CITACAO = re.compile(r"\[(\d+)\]")


def cited_numbers(text: str, total: int) -> set[int]:
    """Números de trecho que aparecem como [n] na resposta, ignorando os que não existem."""
    return {n for n in map(int, _CITACAO.findall(text)) if 1 <= n <= total}


# "Sim"/"não" no começo, com algo ainda a confirmar: o cliente guarda o "sim" e esquece
# a condição. O prompt já proíbe, mas o modelo às vezes ignora (rodada de 2026-12-01),
# então o código confere. Sem nada em confirmar_antes, um "não" direto pode ser certo.
# Só "Sim," / "Não." etc.: a palavra sozinha como resposta. "Não encontramos..." ou
# "Não é preciso..." começam com "não" sem ser um veredito categórico.
_ABERTURA_CATEGORICA = re.compile(r"^\W*(sim|não|nao)\s*[,.!;:—-]", re.IGNORECASE)

REVISAO = "\n\n<revisao>{notas}\nGere a sugestão de novo corrigindo isso.</revisao>"
NOTA_ABERTURA = (
    'Sua sugestão anterior começava com "{palavra}", mas a resposta depende do que está '
    'em confirmar_antes. Comece pela regra e pela condição, sem "sim" nem "não" no início.'
)
NOTA_CONTRADICAO = (
    "Sua sugestão anterior contradizia um fato decidido pelo sistema: {descricao}. Os "
    "fatos decididos são certos; a resposta tem que concordar com eles."
)


def abertura_categorica(sugestao: SugestaoModelo) -> str | None:
    """A palavra ("Sim", "Não") se a sugestão abre com ela e ainda tem algo a confirmar."""
    if not sugestao.confirmar_antes:
        return None
    m = _ABERTURA_CATEGORICA.match(sugestao.resposta_cliente)
    return m.group(1) if m else None


def reescrever_pergunta(chat: ChatProvider, mensagem_cliente: str) -> ChatResult:
    """Traduz a mensagem do cliente para os termos das políticas, só para a busca.

    "O celular nunca chegou" não tem nenhuma palavra em comum com "data prevista de
    entrega", e o embedding também não aproxima os dois o bastante. O modelo conhece os
    dois jeitos de falar. O texto reescrito só vai para a busca: o prompt da sugestão
    continua com a mensagem original do cliente.
    """
    return chat.complete(
        system=REESCRITA_SYSTEM,
        user=f"<mensagem_cliente>\n{mensagem_cliente}\n</mensagem_cliente>",
    )


def consulta_de_busca(mensagem_cliente: str, reescrita: str) -> str:
    # Original + reescrita: a reescrita acrescenta termos, mas não pode tirar os do
    # cliente, que já funcionavam nos outros casos.
    return f"{mensagem_cliente}\n{reescrita.strip()}"


# Resposta padrão quando a pergunta não é sobre cartão de crédito. Não promete
# encaminhamento nem retorno: o atendente decide o que fazer (confirmar_antes).
RESPOSTA_FORA_DO_ESCOPO = SugestaoModelo(
    resposta_cliente=(
        "Esse assunto não está nas políticas de cartão de crédito que uso para responder, "
        "então não consigo te passar uma informação segura sobre ele por aqui."
    ),
    confirmar_antes=[
        "A pergunta está fora das políticas de cartão: confirme a resposta na política ou "
        "no canal responsável pelo assunto antes de responder ao cliente."
    ],
)


@dataclass(frozen=True)
class SugestaoGerada:
    sugestao: SugestaoModelo
    trechos: list[SearchResult]
    citadas: set[int]  # números dos trechos que aparecem como [n] na sugestão
    uso: ChatResult  # soma das chamadas, se houve uma segunda
    consulta: str = ""  # o que foi para a busca (a mensagem, ou ela + a reescrita)
    # A primeira abriu com "sim"/"não" ou contradisse um fato, e foi gerada de novo.
    regenerada: bool = False
    abertura_categorica: bool = False  # mesmo depois de gerar de novo
    contradicoes: list[str] = field(default_factory=list)  # idem, fatos contraditos
    # Só com as regras ligadas: o que o modelo extraiu, o que as regras decidiram e o
    # bloco que foi para o prompt (o juiz recebe o mesmo bloco).
    extracao: ExtracaoCaso | None = None
    decisoes: list[Decisao] = field(default_factory=list)
    fatos: str = ""
    chamadas: list[ChamadaFerramenta] = field(default_factory=list)  # tools na extração
    mensagem: str = ""  # a mensagem como foi ao modelo, com os dados pessoais mascarados
    pii: list[str] = field(default_factory=list)  # tipos de dado pessoal mascarados
    fora_do_escopo: bool = False  # respondida com a resposta padrão, sem o modelo principal

    @property
    def avisos(self) -> list[str]:
        avisos = [
            f"A resposta pode contradizer um fato decidido pelo sistema ({c}): confira "
            "antes de enviar."
            for c in self.contradicoes
        ]
        if self.pii:
            avisos.append(
                "Dados pessoais mascarados antes de ir ao modelo: " + ", ".join(self.pii) + "."
            )
        if self.abertura_categorica:
            avisos.append(
                "A resposta começa com sim ou não, mas depende do que está em "
                "confirmar_antes: confira antes de enviar."
            )
        return avisos


def notas_de_revisao(sugestao: SugestaoModelo, decisoes: Sequence[Decisao]) -> list[str]:
    """O que corrigir numa segunda tentativa; lista vazia se a sugestão está boa."""
    notas = [
        NOTA_CONTRADICAO.format(descricao=c)
        for c in contradicoes(sugestao.resposta_cliente, decisoes)
    ]
    palavra = abertura_categorica(sugestao)
    if palavra:
        notas.append(NOTA_ABERTURA.format(palavra=palavra))
    return notas


def sugerir(
    mensagem_cliente: str,
    chat: ChatProvider,
    retriever: Retriever,
    k: int = DEFAULT_K,
    reescrever: bool = False,
    regras: bool = False,
    hoje: date | None = None,
    ferramentas: Sequence[Ferramenta] = (),
    limiar_fora_do_escopo: float | None = None,
) -> SugestaoGerada:
    """O fluxo inteiro do RAG: busca, monta o prompt, chama o modelo e acha as citações.

    Com `regras`, antes de tudo o modelo extrai os dados do caso e as regras em código
    decidem prazos e valores (data de referência `hoje`, que o eval fixa). As decisões
    entram no prompt como fatos que a resposta não pode contradizer. Se a extração
    falhar, segue sem os fatos: é o mesmo caminho de antes.

    Se a sugestão abre com "sim"/"não" e ainda tem algo a confirmar, ou se contradiz um
    fato decidido (checagem por regex em contradicoes.py), gera de novo uma vez, dizendo
    ao modelo o que corrigir. Se insistir, a sugestão sai com um aviso.
    Antes de tudo, dados pessoais da mensagem são mascarados (pii.py): daqui para a
    frente, inclusive nos logs e nas rodadas salvas, só circula a versão mascarada.

    Com `limiar_fora_do_escopo` (e as regras ligadas): se a extração diz que o assunto
    não é cartão, nenhuma regra nem tool se aplicou e nenhum trecho passa do limiar de
    similaridade, devolve a resposta padrão sem chamar o modelo principal.

    Fica fora da rota para o script de avaliação rodar exatamente o mesmo caminho.
    """
    mascarado = mascarar(mensagem_cliente)
    mensagem_cliente = mascarado.texto
    consulta, uso_reescrita = mensagem_cliente, None
    if reescrever:
        uso_reescrita = reescrever_pergunta(chat, mensagem_cliente)
        consulta = consulta_de_busca(mensagem_cliente, uso_reescrita.text)
    hoje = hoje or date.today()
    extracao, decisoes, uso_extracao, chamadas = None, [], None, []
    if regras:
        try:
            extraida = extrair(chat, mensagem_cliente, hoje, ferramentas)
            extracao, uso_extracao, chamadas = extraida.extracao, extraida.uso, extraida.chamadas
            decisoes = decidir(extraida.fatos, hoje)
        except LLMOutputError:
            logger.warning("Falha na extração; seguindo sem os fatos decididos")
    fatos = formatar_fatos(decisoes, hoje)
    trechos = retriever.retrieve(consulta, k)
    if (
        limiar_fora_do_escopo is not None
        and uso_extracao is not None
        and extracao is not None
        and extracao.tipo_caso == "fora_do_escopo"
        and not decisoes
        and not chamadas
        and retriever.similaridade_maxima(consulta) < limiar_fora_do_escopo
    ):
        return SugestaoGerada(
            sugestao=RESPOSTA_FORA_DO_ESCOPO,
            trechos=trechos,
            citadas=set(),
            uso=uso_extracao,
            consulta=consulta,
            extracao=extracao,
            mensagem=mensagem_cliente,
            pii=mascarado.tipos,
            fora_do_escopo=True,
        )
    user = build_user_prompt(mensagem_cliente, trechos, fatos)
    result = chat.complete_structured(system=SUGESTAO_SYSTEM, user=user, output=SugestaoModelo)
    sugestao, uso, regenerada = result.output, result.usage, False
    for anterior in (uso_extracao, uso_reescrita):
        if anterior:
            uso = somar_uso(anterior, uso)

    notas = notas_de_revisao(sugestao, decisoes)
    if notas:
        try:
            result = chat.complete_structured(
                system=SUGESTAO_SYSTEM,
                user=user + REVISAO.format(notas="\n".join(notas)),
                output=SugestaoModelo,
            )
            sugestao, uso, regenerada = result.output, somar_uso(uso, result.usage), True
        except LLMOutputError:
            # A segunda tentativa falhou: fica a primeira, que vai sair com o aviso.
            logger.warning("Falha ao gerar de novo; mantendo a primeira sugestão")

    citadas = cited_numbers(
        " ".join([sugestao.resposta_cliente, *sugestao.confirmar_antes]), len(trechos)
    )
    return SugestaoGerada(
        sugestao=sugestao,
        trechos=trechos,
        citadas=citadas,
        uso=uso,
        consulta=consulta,
        regenerada=regenerada,
        abertura_categorica=abertura_categorica(sugestao) is not None,
        contradicoes=contradicoes(sugestao.resposta_cliente, decisoes),
        extracao=extracao,
        decisoes=decisoes,
        fatos=fatos,
        chamadas=chamadas,
        mensagem=mensagem_cliente,
        pii=mascarado.tipos,
    )
