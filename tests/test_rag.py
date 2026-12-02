from datetime import date

from pydantic import BaseModel

from copiloto.extracao import ExtracaoCaso, QuandoFoi
from copiloto.llm import FakeChat
from copiloto.prompts import EXTRACAO_SYSTEM, REESCRITA_SYSTEM, SUGESTAO_SYSTEM
from copiloto.rag import (
    RESPOSTA_FORA_DO_ESCOPO,
    FakeRetriever,
    SugestaoModelo,
    abertura_categorica,
    cited_numbers,
    documentos_mais_relevantes,
    format_context,
    montar_prompt_sugestao,
    sugerir,
)
from copiloto.store import SearchResult

A = SearchResult("POL-CART-002", "Perda e roubo", "Segunda via", "Custa R$ 15.", 0.6)
B = SearchResult("POL-CART-006", "Tarifas", "Outras tarifas", "Saque: R$ 18.", 0.5)


def test_format_context_numbers_each_passage() -> None:
    assert format_context([A, B]) == (
        "[1] POL-CART-002 > Segunda via\nCusta R$ 15.\n\n"
        "[2] POL-CART-006 > Outras tarifas\nSaque: R$ 18."
    )


def test_format_context_says_when_nothing_was_found() -> None:
    assert format_context([]) == "(nenhum trecho encontrado)"


def test_user_prompt_puts_passages_before_the_message() -> None:
    prompt = montar_prompt_sugestao("Perdi o cartão", [A])

    assert prompt.index("<trechos>") < prompt.index("<mensagem_cliente>")
    assert prompt.endswith("<mensagem_cliente>\nPerdi o cartão\n</mensagem_cliente>")


def test_cited_numbers_ignores_numbers_outside_the_passages() -> None:
    assert cited_numbers("Custa R$ 15 [1], saque R$ 18 [2] e [7].", total=2) == {1, 2}
    assert cited_numbers("Sem citação.", total=2) == set()


def test_fake_retriever_respects_k() -> None:
    assert FakeRetriever([A, B]).retrieve("x", k=1) == [A]


SIM = SugestaoModelo(
    resposta_cliente="Sim, ainda é possível contestar [1].",
    confirmar_antes=["Confirmar a data da compra [1]."],
)
SEM_SIM = SugestaoModelo(
    resposta_cliente="A contestação vale até 90 dias da compra [1].",
    confirmar_antes=["Confirmar a data da compra [1]."],
)


def test_categorical_opening_counts_only_with_something_to_confirm() -> None:
    assert abertura_categorica(SIM) == "Sim"
    assert abertura_categorica(SIM.model_copy(update={"confirmar_antes": []})) is None
    assert abertura_categorica(SEM_SIM) is None
    # "Simulação" começa com "Sim", mas não é a palavra "sim".
    assert (
        abertura_categorica(SIM.model_copy(update={"resposta_cliente": "Simulação [1]."})) is None
    )
    assert (
        abertura_categorica(SIM.model_copy(update={"resposta_cliente": "Não, a tarifa..."}))
        == "Não"
    )
    # "Não encontramos" não é um "não" categórico: a palavra precisa vir sozinha.
    nao_encontramos = "Não encontramos essa informação nas políticas."
    assert abertura_categorica(SIM.model_copy(update={"resposta_cliente": nao_encontramos})) is None


def test_sugerir_generates_again_once_when_it_opens_with_sim() -> None:
    chat = FakeChat(structured=[SIM, SEM_SIM])

    gerada = sugerir("faz 2 meses, dá pra contestar?", chat, FakeRetriever([A]))

    assert len(chat.calls) == 2
    assert "<revisao>" not in chat.calls[0][1]
    assert 'começava com "Sim"' in chat.calls[1][1]
    assert gerada.sugestao == SEM_SIM
    assert gerada.regenerada
    assert gerada.avisos == []


def test_sugerir_warns_when_the_model_insists() -> None:
    chat = FakeChat(structured=[SIM, SIM])

    gerada = sugerir("?", chat, FakeRetriever([A]))

    assert len(chat.calls) == 2  # só uma segunda tentativa
    assert gerada.abertura_categorica
    assert gerada.avisos


def test_sugerir_calls_once_when_the_opening_is_fine() -> None:
    chat = FakeChat(structured=SEM_SIM)

    gerada = sugerir("?", chat, FakeRetriever([A]))

    assert len(chat.calls) == 1
    assert not gerada.regenerada


def test_sugerir_keeps_the_first_suggestion_if_the_retry_fails() -> None:
    class Outra(BaseModel):
        x: int

    chat = FakeChat(structured=[SIM, Outra(x=1)])  # 2ª chamada: saída inválida

    gerada = sugerir("?", chat, FakeRetriever([A]))

    assert gerada.sugestao == SIM
    assert not gerada.regenerada
    assert gerada.avisos


def test_rewrite_goes_to_the_search_but_the_prompt_keeps_the_original_message() -> None:
    class RecordingRetriever:
        def __init__(self) -> None:
            self.consultas: list[str] = []

        def retrieve(self, query: str, k: int = 3) -> list[SearchResult]:
            self.consultas.append(query)
            return [A]

        def max_similarity(self, query: str) -> float:
            return 0.0

    chat = FakeChat(text="produto não entregue prazo para abrir disputa", structured=SEM_SIM)
    retriever = RecordingRetriever()

    gerada = sugerir("o celular nunca chegou", chat, retriever, reescrever=True)

    assert retriever.consultas == [
        "o celular nunca chegou\nproduto não entregue prazo para abrir disputa"
    ]
    assert gerada.consulta == retriever.consultas[0]
    assert chat.calls[0][0] == REESCRITA_SYSTEM
    assert "<mensagem_cliente>\no celular nunca chegou\n</mensagem_cliente>" in chat.calls[1][1]
    assert "produto não entregue" not in chat.calls[1][1]


def test_without_rewrite_the_search_uses_the_message() -> None:
    chat = FakeChat(structured=SEM_SIM)

    gerada = sugerir("o celular nunca chegou", chat, FakeRetriever([A]))

    assert gerada.consulta == "o celular nunca chegou"
    assert len(chat.calls) == 1


def test_most_relevant_documents_sum_the_scores_of_their_passages() -> None:
    # POL-CART-006 tem o 2º e o 4º trecho: somados, passam o 1º trecho sozinho.
    b2 = SearchResult("POL-CART-006", "Tarifas", "Anuidade", "...", 0.3)
    c = SearchResult("POL-CART-005", "Limite", "Pedido", "...", 0.2)

    ids, scores = documentos_mais_relevantes([A, B, c, b2], 2)

    assert ids == ["POL-CART-006", "POL-CART-002"]
    assert scores == {"POL-CART-006": 0.8, "POL-CART-002": 0.6}


HOJE = date(2026, 12, 1)
EXTRACAO_FORA_DO_PRAZO = ExtracaoCaso(
    tipo_caso="compra_nao_reconhecida",
    assuntos=["prazo_contestacao"],
    data_compra=QuandoFoi(quantidade=4, unidade="meses"),
)


def test_with_rules_the_decided_facts_go_between_passages_and_message() -> None:
    chat = FakeChat(structured=[EXTRACAO_FORA_DO_PRAZO, SEM_SIM])

    gerada = sugerir(
        "faz 4 meses, dá pra contestar?", chat, FakeRetriever([A]), regras=True, hoje=HOJE
    )

    assert len(chat.calls) == 2  # extração + sugestão
    assert chat.calls[0][0] == EXTRACAO_SYSTEM
    system, user = chat.calls[1]
    assert system == SUGESTAO_SYSTEM  # o system não muda: continua no cache
    assert (
        user.index("</trechos>")
        < user.index("<fatos_decididos>")
        < user.index("<mensagem_cliente>")
    )
    assert "POL-CART-001 > Prazo para contestar: fora_do_prazo." in user
    assert "data de hoje (01/12/2026)" in user
    assert [d.resultado for d in gerada.decisoes] == ["fora_do_prazo"]
    assert gerada.extracao == EXTRACAO_FORA_DO_PRAZO
    assert gerada.fatos in user


def test_missing_data_tells_the_model_what_to_ask() -> None:
    sem_data = EXTRACAO_FORA_DO_PRAZO.model_copy(update={"data_compra": None})
    chat = FakeChat(structured=[sem_data, SEM_SIM])

    gerada = sugerir("dá pra contestar?", chat, FakeRetriever([A]), regras=True, hoje=HOJE)

    assert "falta_dado" in gerada.fatos
    assert "Perguntar ao cliente: Qual a data da compra contestada?" in gerada.fatos


def test_without_rules_the_prompt_is_the_same_as_before() -> None:
    chat = FakeChat(structured=SEM_SIM)

    gerada = sugerir("?", chat, FakeRetriever([A]), hoje=HOJE)

    assert chat.calls == [(SUGESTAO_SYSTEM, montar_prompt_sugestao("?", [A]))]
    assert gerada.fatos == ""
    assert gerada.decisoes == []


def test_no_rule_applies_no_block() -> None:
    chat = FakeChat(structured=[ExtracaoCaso(tipo_caso="outro"), SEM_SIM])

    gerada = sugerir("?", chat, FakeRetriever([A]), regras=True, hoje=HOJE)

    assert chat.calls[1][1] == montar_prompt_sugestao("?", [A])
    assert gerada.fatos == ""


def test_a_failed_extraction_falls_back_to_the_plain_prompt() -> None:
    # Só tem SugestaoModelo: a extração recebe o tipo errado e dá LLMOutputError.
    chat = FakeChat(structured=SEM_SIM)

    gerada = sugerir("?", chat, FakeRetriever([A]), regras=True, hoje=HOJE)

    assert gerada.sugestao == SEM_SIM
    assert gerada.extracao is None
    assert chat.calls[-1] == (SUGESTAO_SYSTEM, montar_prompt_sugestao("?", [A]))


CARTAO_VIRTUAL = ExtracaoCaso(tipo_caso="perda_roubo_clonagem", assuntos=["cartao_provisorio"])
COM_CONDICAO = SugestaoModelo(
    resposta_cliente="O cartão virtual depende do motivo do bloqueio [1].", confirmar_antes=[]
)
SEM_CONDICAO = SugestaoModelo(
    resposta_cliente="O cartão virtual fica disponível em até 1 hora [1].", confirmar_antes=[]
)


def test_a_contradiction_with_the_facts_generates_again_with_a_note() -> None:
    chat = FakeChat(structured=[CARTAO_VIRTUAL, COM_CONDICAO, SEM_CONDICAO])

    gerada = sugerir("?", chat, FakeRetriever([A]), regras=True, hoje=HOJE)

    assert len(chat.calls) == 3  # extração, sugestão, de novo
    assert "contradizia um fato decidido" in chat.calls[2][1]
    assert "cartão virtual" in chat.calls[2][1]
    assert gerada.sugestao == SEM_CONDICAO
    assert gerada.regenerada
    assert gerada.avisos == []


def test_a_persistent_contradiction_becomes_a_warning() -> None:
    chat = FakeChat(structured=[CARTAO_VIRTUAL, COM_CONDICAO, COM_CONDICAO])

    gerada = sugerir("?", chat, FakeRetriever([A]), regras=True, hoje=HOJE)

    assert len(chat.calls) == 3
    assert gerada.contradicoes
    assert "contradizer um fato decidido" in gerada.avisos[0]


FORA = ExtracaoCaso(tipo_caso="fora_do_escopo")
POUCO_PARECIDO = SearchResult("POL-CART-005", "Limite", "Limite online", "...", 0.3)
MUITO_PARECIDO = SearchResult("POL-CART-005", "Limite", "Limite online", "...", 0.8)


def test_out_of_scope_gets_the_standard_answer_without_the_main_model() -> None:
    chat = FakeChat(structured=[FORA, SEM_SIM])

    gerada = sugerir(
        "rendimento da poupança?",
        chat,
        FakeRetriever([POUCO_PARECIDO]),
        regras=True,
        hoje=HOJE,
        limiar_fora_do_escopo=0.65,
    )

    assert len(chat.calls) == 1  # só a extração
    assert gerada.fora_do_escopo
    assert gerada.sugestao == RESPOSTA_FORA_DO_ESCOPO
    assert gerada.sugestao.confirmar_antes  # o atendente sabe que precisa confirmar


def test_a_close_passage_overrides_the_out_of_scope_label() -> None:
    # Rede de segurança: a extração pode errar, e um trecho muito parecido sugere que
    # a política cobre o assunto. Aí o modelo responde normalmente.
    chat = FakeChat(structured=[FORA, SEM_SIM])
    gerada = sugerir(
        "?", chat, FakeRetriever([MUITO_PARECIDO]), regras=True, limiar_fora_do_escopo=0.65
    )
    assert not gerada.fora_do_escopo
    assert len(chat.calls) == 2


def test_without_threshold_out_of_scope_still_goes_to_the_model() -> None:
    chat = FakeChat(structured=[FORA, SEM_SIM])
    gerada = sugerir("?", chat, FakeRetriever([POUCO_PARECIDO]), regras=True)
    assert not gerada.fora_do_escopo


def test_personal_data_is_masked_before_any_model_call() -> None:
    chat = FakeChat(structured=[ExtracaoCaso(), SEM_SIM])

    gerada = sugerir(
        "meu cpf é 529.982.247-25 e o cartão 4111 1111 1111 1111",
        chat,
        FakeRetriever([A]),
        regras=True,
        hoje=HOJE,
    )

    for _, user in chat.calls:
        assert "529.982.247-25" not in user
        assert "4111 1111 1111 1111" not in user
    assert "[cartão final 1111]" in chat.calls[1][1]
    assert gerada.mensagem == "meu cpf é [CPF] e o cartão [cartão final 1111]"
    assert gerada.pii == ["cartao", "cpf"]
    assert "Dados pessoais mascarados" in gerada.avisos[-1]
