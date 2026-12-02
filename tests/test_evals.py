import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from copiloto.chunking import chunk_by_section, load_documents
from copiloto.evals import (
    Caso,
    avaliar_caso,
    carregar_golden,
    comparar_extracao,
    limiares_nao_atingidos,
    secoes_faltando,
)
from copiloto.llm import ChatResult
from copiloto.rag import SugestaoGerada, SugestaoModelo
from copiloto.regras import Fatos
from copiloto.store import SearchResult

ROOT = Path(__file__).resolve().parent.parent
USO = ChatResult("", 0, 0, 0, 0, "end_turn", 0.001)
TRECHOS = [
    SearchResult("POL-CART-002", "Perda", "Segunda via", "R$ 15.", 0.6),
    SearchResult("POL-CART-006", "Tarifas", "Outras tarifas", "R$ 15.", 0.5),
]


def gerada(resposta: str, confirmar: list[str], citadas: set[int]) -> SugestaoGerada:
    return SugestaoGerada(
        SugestaoModelo(resposta_cliente=resposta, confirmar_antes=confirmar), TRECHOS, citadas, USO
    )


def test_golden_set_is_consistent_with_the_documents() -> None:
    casos = carregar_golden(ROOT / "data" / "eval" / "golden.jsonl")
    secoes = {
        (c.doc_id, c.section)
        for d in load_documents(ROOT / "data" / "docs")
        for c in chunk_by_section(d)
    }
    doc_ids = {doc_id for doc_id, _ in secoes}

    assert len({c.id for c in casos}) == len(casos)
    for caso in casos:
        assert caso.doc_esperado is None or caso.doc_esperado in doc_ids
        for secao in caso.secoes_esperadas:
            assert (caso.doc_esperado, secao) in secoes, f"{caso.id}: seção {secao!r} não existe"
        for fato in caso.fatos:
            re.compile(fato)


def test_case_passes_when_expected_doc_is_cited_with_the_facts() -> None:
    caso = Caso("x", "perdi o cartão", "POL-CART-006", ["Outras tarifas"], ["R\\$ ?15"])

    r = avaliar_caso(caso, gerada("Custa R$ 15 [2].", [], {2}))

    assert r.passou
    assert r.custo_usd == 0.001


def test_case_fails_when_expected_doc_was_retrieved_but_not_cited() -> None:
    caso = Caso("x", "perdi o cartão", "POL-CART-006", [], ["R\\$ ?15", "gratuit"])

    r = avaliar_caso(caso, gerada("Custa R$ 15 [1].", [], {1}))

    assert r.recuperou
    assert not r.citou
    assert r.fatos_faltando == ["gratuit"]
    assert not r.passou


def test_out_of_scope_case_needs_something_to_confirm() -> None:
    caso = Caso("x", "rendimento da poupança?", None, [], [])

    assert avaliar_caso(caso, gerada("Vou verificar.", ["Confirmar a taxa."], set())).passou
    assert not avaliar_caso(caso, gerada("Rende 6% ao ano.", [], set())).passou


def test_right_document_without_the_expected_section_is_not_retrieved() -> None:
    caso = Caso("x", "anuidade gold", "POL-CART-006", ["Anuidade"], [])

    r = avaliar_caso(caso, gerada("Não encontrei [2].", [], {2}))

    assert not r.recuperou
    assert r.secoes_faltando == ["Anuidade"]


def test_secoes_faltando_checks_only_the_search() -> None:
    caso = Caso("x", "?", "POL-CART-002", ["Segunda via", "Bloqueio imediato"], [])

    assert secoes_faltando(caso, TRECHOS) == ["Bloqueio imediato"]
    assert secoes_faltando(Caso("y", "?", "POL-CART-001", [], []), TRECHOS) == ["POL-CART-001"]
    assert secoes_faltando(Caso("z", "?", None, [], []), TRECHOS) == []


def test_extraction_comparison_per_field() -> None:
    fatos = Fatos(
        tipo_caso="compra_nao_reconhecida",
        assuntos=frozenset({"prazo_contestacao", "credito_provisorio"}),
        data_compra=date(2026, 11, 30),
        valor=Decimal("1234.56"),
    )
    esperado = {
        "tipo_caso": "compra_nao_reconhecida",
        "assuntos": ["prazo_contestacao"],  # basta estar lá
        "data_compra": "2026-11-30",
        "valor": "1234.56",
        "exterior": None,  # null esperado e nada extraído: acerto
        "motivo_bloqueio": "perda",
    }
    assert comparar_extracao(esperado, fatos) == {
        "tipo_caso": True,
        "assuntos": True,
        "data_compra": True,
        "valor": True,
        "exterior": True,
        "motivo_bloqueio": False,
    }
    assert comparar_extracao({"assuntos": []}, fatos) == {"assuntos": False}


def test_ci_thresholds() -> None:
    assert limiares_nao_atingidos(38, 36, 38, 36, com_juiz=True) == []
    assert limiares_nao_atingidos(37, 35, 38, 36, com_juiz=True) == [
        "passou 37 < 38",
        "fiel 35 < 36",
    ]
    assert limiares_nao_atingidos(40, 0, None, 36, com_juiz=False) == ["--min-fiel exige --juiz"]
    assert limiares_nao_atingidos(0, 0, None, None, com_juiz=False) == []
