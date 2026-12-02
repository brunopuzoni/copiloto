"""Regras das políticas em código: prazos, valores e condições decididos sem LLM.

O LLM lê a mensagem e extrai os dados (extracao.py); estas funções recebem esses dados,
já como `date` e `Decimal`, mais a data de referência (`hoje`), e decidem. São funções
puras: mesma entrada, mesma saída, sem rede nem relógio. Por isso dá para testar as
fronteiras (dia 90 x 91, R$ 1.000,00 x 1.000,01, 72 horas) e o eval fica determinístico.

Dado que falta nunca vira chute: a decisão sai como `falta_dado`, com a regra e o que
perguntar ao cliente. Quem monta o prompt transforma isso em item de `confirmar_antes`.

Dias úteis não são calculados aqui (precisariam do calendário de feriados): as regras só
repassam o prazo em dias úteis que a política dá. Dias corridos, sim, são contados.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal, get_args

TipoCaso = Literal[
    "compra_nao_reconhecida",
    "perda_roubo_clonagem",
    "produto_nao_entregue",
    "cancelamento_estorno",
    "limite",
    "outro",
    "fora_do_escopo",
]

MotivoBloqueio = Literal["perda", "roubo", "furto", "clonagem"]

# O que o cliente quer saber. Cada assunto liga uma regra abaixo; uma regra também liga
# quando o dado que ela usa aparece na mensagem (ex.: a data de uma compra não reconhecida
# liga o prazo de contestação mesmo que o cliente não pergunte do prazo).
Assunto = Literal[
    "status_contestacao",
    "prazo_contestacao",
    "credito_provisorio",
    "prazo_resposta_contestacao",
    "compras_antes_do_bloqueio",
    "segunda_via",
    "cartao_provisorio",
    "desbloqueio",
    "abrir_disputa",
    "credito_disputa",
    "prazo_estorno",
    "cobranca_em_dobro",
    "novo_pedido_limite",
    "resposta_aumento_limite",
    "limite_apos_pagamento",
    "reducao_limite",
    "limite_online",
]
ASSUNTOS: tuple[str, ...] = get_args(Assunto)

FALTA_DADO = "falta_dado"

# Números das políticas (data/docs/). Se a política mudar, muda aqui e nos testes.
PRAZO_CONTESTACAO_DIAS = 90  # POL-CART-001
LIMITE_CREDITO_PROVISORIO = Decimal("1000.00")  # POL-CART-001
HORAS_ANTES_DO_BLOQUEIO = 72  # POL-CART-002
CUSTO_SEGUNDA_VIA_PERDA = Decimal("15.00")  # POL-CART-002
DISPUTA_DE_DIAS, DISPUTA_ATE_DIAS = 15, 120  # POL-CART-003
NOVO_PEDIDO_LIMITE_DIAS = 90  # POL-CART-005


StatusContestacao = Literal["em_analise", "procedente", "improcedente"]


@dataclass(frozen=True)
class ContestacaoNoSistema:
    """O que o sistema de contestações diz (via tool), não o que o cliente diz."""

    protocolo: str
    data_abertura: date
    exterior: bool
    status: StatusContestacao


@dataclass(frozen=True)
class CartaoNoSistema:
    final: str
    bloqueado: bool
    motivo_bloqueio: MotivoBloqueio | None
    data_bloqueio: date | None


@dataclass(frozen=True)
class Fatos:
    """O que se sabe do caso, já em tipos de Python. None = a mensagem não diz."""

    tipo_caso: TipoCaso | None = None
    assuntos: frozenset[Assunto] = frozenset()
    data_compra: date | None = None
    data_prevista_entrega: date | None = None
    data_recusa_limite: date | None = None
    valor: Decimal | None = None
    cartao_com_cliente: bool | None = None
    compartilhou_senha: bool | None = None
    motivo_bloqueio: MotivoBloqueio | None = None
    exterior: bool | None = None
    horas_antes_do_bloqueio: int | None = None
    compra_depois_do_bloqueio: bool | None = None
    comprovante_contato_loja: bool | None = None
    # Dos sistemas (tools). "nao_encontrado" guarda o número que o cliente deu.
    contestacao: ContestacaoNoSistema | None = None
    protocolo_nao_encontrado: str | None = None
    cartao: CartaoNoSistema | None = None
    cartao_nao_encontrado: str | None = None
    # Havia tools de consulta na extração? Sem elas, não dá para saber se o cliente deu
    # o protocolo (o número não é um campo extraído), então não se pede o protocolo.
    consultou_sistemas: bool = False


@dataclass(frozen=True)
class Decisao:
    politica: str  # "POL-CART-001"
    regra: str  # nome da seção da política
    resultado: str  # "dentro_do_prazo", "fora_do_prazo", ..., ou FALTA_DADO
    motivo: str  # frase pronta, em português, com os números
    valores: dict[str, str] = field(default_factory=dict)  # o que entrou na conta
    perguntar: str | None = None  # só em falta_dado: o que perguntar ao cliente

    @property
    def falta_dado(self) -> bool:
        return self.resultado == FALTA_DADO


def reais(valor: Decimal) -> str:
    """Decimal("1234.5") -> "R$ 1.234,50" (formato brasileiro)."""
    # O format usa "," para milhar e "." para decimal; troca os dois via um marcador.
    texto = f"{valor:,.2f}".replace(",", "#").replace(".", ",").replace("#", ".")
    return f"R$ {texto}"


def data_br(d: date) -> str:
    return d.strftime("%d/%m/%Y")


def plural(n: int, singular: str, plural: str) -> str:
    return f"{n} {singular if n == 1 else plural}"


# --- POL-CART-001: contestação de compra não reconhecida ---------------------------


def prazo_contestacao(data_compra: date | None, hoje: date) -> Decisao:
    pol, regra = "POL-CART-001", "Prazo para contestar"
    regra_texto = (
        f"o prazo é de até {PRAZO_CONTESTACAO_DIAS} dias corridos a partir da data da "
        "compra; depois disso, a contestação só é aberta com aprovação da supervisão e "
        "sem crédito provisório"
    )
    if data_compra is None or data_compra > hoje:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"Sem a data da compra não dá para saber se está no prazo: {regra_texto}.",
            perguntar="Qual a data da compra contestada?",
        )
    dias = (hoje - data_compra).days
    n_dias = plural(dias, "dia", "dias")
    valores = {"data_compra": data_br(data_compra), "dias_desde_a_compra": str(dias)}
    if dias <= PRAZO_CONTESTACAO_DIAS:
        limite = data_compra + timedelta(days=PRAZO_CONTESTACAO_DIAS)
        return Decisao(
            pol,
            regra,
            "dentro_do_prazo",
            f"A compra de {data_br(data_compra)} foi há {n_dias}: está dentro do prazo "
            f"de {PRAZO_CONTESTACAO_DIAS} dias corridos, que vai até {data_br(limite)}.",
            valores,
        )
    return Decisao(
        pol,
        regra,
        "fora_do_prazo",
        f"A compra de {data_br(data_compra)} foi há {n_dias}: passou o prazo de "
        f"{PRAZO_CONTESTACAO_DIAS} dias corridos. A contestação só pode ser aberta com "
        "aprovação da supervisão, e o crédito provisório não se aplica.",
        valores,
    )


def credito_provisorio(valor: Decimal | None, data_compra: date | None, hoje: date) -> Decisao:
    pol, regra = "POL-CART-001", "Crédito provisório"
    if data_compra is not None and (hoje - data_compra).days > PRAZO_CONTESTACAO_DIAS:
        return Decisao(
            pol,
            regra,
            "sem_credito_provisorio",
            "Fora do prazo de 90 dias, o crédito provisório não se aplica.",
            {"data_compra": data_br(data_compra)},
        )
    limite = reais(LIMITE_CREDITO_PROVISORIO)
    if valor is None or valor <= 0:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"Contestações de até {limite} por compra recebem crédito provisório em até 2 "
            "dias úteis; acima disso, o crédito provisório depende da análise inicial, "
            "feita em até 5 dias úteis.",
            perguntar="Qual o valor da compra contestada?",
        )
    valores = {"valor": reais(valor), "limite": limite}
    if valor <= LIMITE_CREDITO_PROVISORIO:
        return Decisao(
            pol,
            regra,
            "credito_provisorio",
            f"A compra de {reais(valor)} está dentro do limite de {limite}: recebe crédito "
            "provisório na fatura em até 2 dias úteis.",
            valores,
        )
    return Decisao(
        pol,
        regra,
        "depende_da_analise",
        f"A compra de {reais(valor)} passa de {limite}: o crédito provisório depende da "
        "análise inicial, feita em até 5 dias úteis.",
        valores,
    )


def prazo_resposta_contestacao(exterior: bool | None) -> Decisao:
    pol, regra = "POL-CART-001", "Prazo de resposta"
    if exterior is None:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            "A análise final sai em até 30 dias corridos; com estabelecimento no exterior, "
            "pode chegar a 60 dias corridos.",
            perguntar="A compra foi em estabelecimento no exterior?",
        )
    if exterior:
        return Decisao(
            pol,
            regra,
            "ate_60_dias",
            "Estabelecimento no exterior: a análise final pode levar até 60 dias corridos, "
            "e o cliente deve ser avisado disso na abertura.",
            {"exterior": "sim"},
        )
    return Decisao(
        pol,
        regra,
        "ate_30_dias",
        "A análise final é concluída em até 30 dias corridos.",
        {"exterior": "não"},
    )


def cartao_fora_do_cliente() -> Decisao:
    return Decisao(
        "POL-CART-001",
        "Passo a passo no atendimento",
        "seguir_bloqueio_antes",
        "O cartão físico não está com o cliente: seguir primeiro o bloqueio da POL-CART-002.",
        {"cartao_com_cliente": "não"},
    )


def prazo_analise_contestacao(c: ContestacaoNoSistema, hoje: date) -> Decisao:
    """Contestação já aberta, consultada no sistema: está dentro do prazo de resposta?"""
    pol = "POL-CART-001"
    abertura = data_br(c.data_abertura)
    valores = {"protocolo": c.protocolo, "data_abertura": abertura, "status": c.status}
    if c.status == "procedente":
        return Decisao(
            pol,
            "Prazo de resposta",
            "concluida_procedente",
            f"A contestação {c.protocolo}, aberta em {abertura}, está concluída no sistema "
            "como procedente (a favor do cliente).",
            valores,
        )
    if c.status == "improcedente":
        return Decisao(
            pol,
            "Crédito provisório",
            "concluida_improcedente",
            f"A contestação {c.protocolo}, aberta em {abertura}, está concluída no sistema "
            "como improcedente (compra considerada legítima): o valor volta a ser cobrado "
            "na fatura seguinte, e o cliente é avisado antes.",
            valores,
        )
    limite = 60 if c.exterior else 30
    vence = c.data_abertura + timedelta(days=limite)
    dias = (hoje - c.data_abertura).days
    n_dias = plural(dias, "dia", "dias")
    onde = "com estabelecimento no exterior" if c.exterior else "nacional"
    valores |= {"dias_em_analise": str(dias), "prazo_dias": str(limite), "vence_em": data_br(vence)}
    if dias <= limite:
        return Decisao(
            pol,
            "Prazo de resposta",
            "dentro_do_prazo_de_resposta",
            f"A contestação {c.protocolo} ({onde}) foi aberta em {abertura}, há {n_dias}, e "
            f"está em análise: a análise final sai em até {limite} dias corridos, ou seja, "
            f"até {data_br(vence)}.",
            valores,
        )
    return Decisao(
        pol,
        "Prazo de resposta",
        "prazo_de_resposta_vencido",
        f"A contestação {c.protocolo} ({onde}) foi aberta em {abertura}, há {n_dias}, e "
        f"ainda está em análise: passou do prazo de {limite} dias corridos, que venceu em "
        f"{data_br(vence)}. A política não diz o que fazer nesse caso.",
        valores,
    )


def contestacao_nao_encontrada(protocolo: str) -> Decisao:
    return Decisao(
        "SISTEMA",
        "Consulta de contestação",
        FALTA_DADO,
        f"O protocolo {protocolo} não foi encontrado no sistema de contestações.",
        {"protocolo": protocolo},
        perguntar="Qual o número correto do protocolo?",
    )


def protocolo_faltando() -> Decisao:
    return Decisao(
        "SISTEMA",
        "Consulta de contestação",
        FALTA_DADO,
        "Sem o número do protocolo não dá para consultar a contestação no sistema.",
        perguntar="Qual o número do protocolo da contestação?",
    )


# --- POL-CART-002: perda, roubo ou clonagem ---------------------------------------


def responsabilidade_compras(
    horas_antes_do_bloqueio: int | None,
    compra_depois_do_bloqueio: bool | None,
    compartilhou_senha: bool | None,
) -> Decisao:
    pol, regra = "POL-CART-002", "Responsabilidade pelas compras"
    if compra_depois_do_bloqueio or (
        horas_antes_do_bloqueio is not None and horas_antes_do_bloqueio < 0
    ):
        return Decisao(
            pol,
            regra,
            "responsabilidade_do_banco",
            "Compras feitas depois do pedido de bloqueio são de responsabilidade do banco.",
            {"momento": "depois do bloqueio"},
        )
    regra_texto = (
        f"compras feitas nas {HORAS_ANTES_DO_BLOQUEIO} horas anteriores ao bloqueio podem ser "
        "contestadas pela POL-CART-001, desde que o cliente não tenha compartilhado a senha; "
        "compras depois do bloqueio são de responsabilidade do banco"
    )
    if horas_antes_do_bloqueio is None:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"Sem saber quando a compra foi feita não dá para decidir: {regra_texto}.",
            perguntar="Quanto tempo antes do bloqueio a compra foi feita?",
        )
    horas = horas_antes_do_bloqueio
    n_horas = plural(horas, "hora", "horas")
    valores = {"horas_antes_do_bloqueio": str(horas)}
    if horas > HORAS_ANTES_DO_BLOQUEIO:
        return Decisao(
            pol,
            regra,
            "caso_a_caso",
            f"A compra foi {n_horas} antes do bloqueio, fora das {HORAS_ANTES_DO_BLOQUEIO} "
            "horas: a política só prevê análise caso a caso para compras com chip e senha "
            "feitas antes desse período.",
            valores,
        )
    if compartilhou_senha is None:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"A compra foi {n_horas} antes do bloqueio, dentro das "
            f"{HORAS_ANTES_DO_BLOQUEIO} horas: pode ser contestada pela POL-CART-001 se o "
            "cliente não compartilhou a senha.",
            valores,
            perguntar="O cliente compartilhou a senha do cartão com alguém?",
        )
    if compartilhou_senha:
        return Decisao(
            pol,
            regra,
            "fora_da_regra_72h",
            f"A compra foi {n_horas} antes do bloqueio, mas o cliente compartilhou a "
            f"senha: a regra das {HORAS_ANTES_DO_BLOQUEIO} horas não se aplica, e a política "
            "não diz o que acontece nesse caso.",
            {**valores, "compartilhou_senha": "sim"},
        )
    return Decisao(
        pol,
        regra,
        "contestavel",
        f"A compra foi {n_horas} antes do bloqueio, dentro das {HORAS_ANTES_DO_BLOQUEIO} "
        "horas, e o cliente não compartilhou a senha: pode ser contestada pela POL-CART-001.",
        {**valores, "compartilhou_senha": "não"},
    )


def segunda_via(motivo: MotivoBloqueio | None) -> Decisao:
    pol, regra = "POL-CART-002", "Segunda via"
    entrega = (
        "O novo cartão chega em até 7 dias úteis nas capitais e 10 dias úteis nas demais cidades."
    )
    perda = reais(CUSTO_SEGUNDA_VIA_PERDA)
    if motivo is None:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"Por perda, a segunda via custa {perda}; por roubo, furto ou clonagem, é "
            f"gratuita. {entrega}",
            perguntar="O cartão foi perdido, roubado, furtado ou clonado?",
        )
    if motivo == "perda":
        return Decisao(
            pol,
            regra,
            "cobrada",
            f"Por perda, a segunda via custa {perda}. {entrega}",
            {"motivo": motivo, "custo": perda},
        )
    return Decisao(
        pol,
        regra,
        "gratuita",
        f"Por {motivo}, a segunda via é gratuita, com boletim de ocorrência ou declaração "
        f"do cliente no aplicativo. {entrega}",
        {"motivo": motivo, "custo": reais(Decimal(0))},
    )


def cartao_provisorio() -> Decisao:
    return Decisao(
        "POL-CART-002",
        "Segunda via",
        "informar",
        "Um cartão virtual provisório fica disponível no aplicativo em até 1 hora após o "
        "bloqueio; a política não põe outra condição.",
    )


def desbloqueio() -> Decisao:
    return Decisao(
        "POL-CART-002",
        "Bloqueio imediato",
        "nao_pode_desbloquear",
        "O bloqueio por perda, roubo ou clonagem é definitivo: o cartão não pode ser desbloqueado.",
    )


def situacao_cartao(c: CartaoNoSistema) -> Decisao:
    if not c.bloqueado:
        return Decisao(
            "SISTEMA",
            "Consulta de cartão",
            "ativo",
            f"O cartão final {c.final} está ativo no sistema (não está bloqueado).",
            {"final": c.final},
        )
    motivo = f" por {c.motivo_bloqueio}" if c.motivo_bloqueio else ""
    quando = f" em {data_br(c.data_bloqueio)}" if c.data_bloqueio else ""
    return Decisao(
        "SISTEMA",
        "Consulta de cartão",
        "bloqueado",
        f"O cartão final {c.final} está bloqueado no sistema{motivo}{quando}.",
        {"final": c.final, "motivo": c.motivo_bloqueio or "não informado"},
    )


def cartao_nao_encontrado(final: str) -> Decisao:
    return Decisao(
        "SISTEMA",
        "Consulta de cartão",
        FALTA_DADO,
        f"Nenhum cartão com final {final} foi encontrado no sistema.",
        {"final": final},
        perguntar="Quais são os 4 últimos dígitos do cartão?",
    )


# --- POL-CART-003: produto não entregue ou serviço não prestado ---------------------


def prazo_disputa(data_prevista_entrega: date | None, hoje: date) -> Decisao:
    pol, regra = "POL-CART-003", "Prazos"
    if data_prevista_entrega is None:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"A disputa pode ser aberta a partir de {DISPUTA_DE_DIAS} dias corridos depois da "
            f"data prevista de entrega, e até {DISPUTA_ATE_DIAS} dias corridos depois dela.",
            perguntar="Qual era a data prevista de entrega?",
        )
    dias = (hoje - data_prevista_entrega).days
    n_dias = plural(dias, "dia", "dias")
    abre = data_prevista_entrega + timedelta(days=DISPUTA_DE_DIAS)
    fecha = data_prevista_entrega + timedelta(days=DISPUTA_ATE_DIAS)
    prevista = data_br(data_prevista_entrega)
    valores = {
        "data_prevista_entrega": prevista,
        "dias_desde_a_data_prevista": str(dias),
        "abre_em": data_br(abre),
        "fecha_em": data_br(fecha),
    }
    if dias < DISPUTA_DE_DIAS:
        return Decisao(
            pol,
            regra,
            "ainda_nao",
            f"A entrega estava prevista para {prevista}, há {n_dias}: a disputa só pode "
            f"ser aberta a partir de {DISPUTA_DE_DIAS} dias corridos depois dessa data, ou "
            f"seja, a partir de {data_br(abre)}.",
            valores,
        )
    if dias <= DISPUTA_ATE_DIAS:
        return Decisao(
            pol,
            regra,
            "dentro_do_prazo",
            f"A entrega estava prevista para {prevista}, há {n_dias}: a disputa pode ser "
            f"aberta agora, até {data_br(fecha)} ({DISPUTA_ATE_DIAS} dias corridos depois).",
            valores,
        )
    return Decisao(
        pol,
        regra,
        "fora_do_prazo",
        f"A entrega estava prevista para {prevista}, há {n_dias}: passou o prazo de "
        f"{DISPUTA_ATE_DIAS} dias corridos para abrir a disputa.",
        valores,
    )


def comprovante_loja(tem_comprovante: bool | None) -> Decisao:
    pol, regra = "POL-CART-003", "Contato prévio com a loja"
    exigencia = (
        "a disputa só é aberta com comprovante de que o cliente tentou resolver com a "
        "loja (e-mail, protocolo da loja ou print da conversa)"
    )
    if tem_comprovante is None:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"{exigencia.capitalize()}; sem ele, o atendente orienta a procurar a loja primeiro.",
            perguntar="O cliente tem comprovante do contato com a loja?",
        )
    if tem_comprovante:
        return Decisao(
            pol,
            regra,
            "tem_comprovante",
            f"{exigencia.capitalize()}: o cliente diz ter esse comprovante, que deve ser pedido.",
            {"comprovante": "sim"},
        )
    return Decisao(
        pol,
        regra,
        "procurar_loja",
        f"{exigencia.capitalize()}: sem ele, a disputa não é aberta, e o cliente deve "
        "procurar a loja primeiro.",
        {"comprovante": "não"},
    )


def credito_disputa() -> Decisao:
    return Decisao(
        "POL-CART-003",
        "Crédito provisório e resposta",
        "sem_credito_provisorio",
        "Não há crédito provisório em disputa de produto não entregue ou serviço não "
        "prestado; a resposta final sai em até 45 dias corridos.",
    )


# --- POL-CART-004: cancelamento e estorno -----------------------------------------


def prazo_estorno() -> Decisao:
    return Decisao(
        "POL-CART-004",
        "Prazo para o estorno aparecer",
        "informar",
        "O cancelamento é feito pela loja. Depois que ela processa, o estorno aparece na "
        "fatura em até 2 faturas (cerca de 60 dias), na maioria dos casos em até 10 dias "
        "úteis.",
    )


def cobranca_em_dobro() -> Decisao:
    return Decisao(
        "POL-CART-004",
        "Cobrança em dobro",
        "credito_provisorio",
        "Cobrança em dobro (mesmo valor, estabelecimento e data) abre contestação "
        "simplificada: o valor duplicado recebe crédito provisório em até 2 dias úteis, "
        "sem limite de valor.",
    )


# --- POL-CART-005: limite ---------------------------------------------------------


def novo_pedido_limite(data_recusa: date | None, hoje: date) -> Decisao:
    pol, regra = "POL-CART-005", "Pedido de aumento"
    if data_recusa is None or data_recusa > hoje:
        return Decisao(
            pol,
            regra,
            FALTA_DADO,
            f"Um novo pedido de aumento só pode ser feito {NOVO_PEDIDO_LIMITE_DIAS} dias "
            "depois de uma recusa.",
            perguntar="Em que data o pedido de aumento foi recusado?",
        )
    libera = data_recusa + timedelta(days=NOVO_PEDIDO_LIMITE_DIAS)
    valores = {"data_recusa": data_br(data_recusa), "pode_pedir_a_partir_de": data_br(libera)}
    if hoje >= libera:
        return Decisao(
            pol,
            regra,
            "pode_pedir",
            f"A recusa foi em {data_br(data_recusa)}: já passaram {NOVO_PEDIDO_LIMITE_DIAS} "
            "dias, e o cliente pode pedir de novo.",
            valores,
        )
    return Decisao(
        pol,
        regra,
        "ainda_nao",
        f"A recusa foi em {data_br(data_recusa)}: um novo pedido só pode ser feito a partir "
        f"de {data_br(libera)} ({NOVO_PEDIDO_LIMITE_DIAS} dias depois da recusa).",
        valores,
    )


def resposta_aumento_limite() -> Decisao:
    return Decisao(
        "POL-CART-005",
        "Pedido de aumento",
        "informar",
        "A resposta do pedido de aumento sai em até 3 dias úteis. O atendente não aprova "
        "aumento manualmente.",
    )


def limite_apos_pagamento() -> Decisao:
    return Decisao(
        "POL-CART-005",
        "Pagamento antecipado",
        "informar",
        "Pagar a fatura antes do vencimento libera o limite em até 1 dia útil depois que o "
        "pagamento é compensado (não na hora).",
    )


def reducao_limite() -> Decisao:
    return Decisao(
        "POL-CART-005",
        "Redução de limite",
        "informar",
        "A redução de limite é feita pelo próprio cliente no aplicativo, com efeito "
        "imediato; o novo limite não pode ser menor que o valor já usado na fatura aberta.",
    )


def limite_online() -> Decisao:
    return Decisao(
        "POL-CART-005",
        "Limite de segurança para compras online",
        "informar",
        "Compras online têm um limite próprio, ajustável no aplicativo entre R$ 0,00 e o "
        "limite total (padrão de R$ 2.000,00 em cartões novos); compras acima dele são "
        "recusadas mesmo havendo limite total.",
    )


# --- Roteamento -------------------------------------------------------------------


def decidir(f: Fatos, hoje: date) -> list[Decisao]:
    """Aplica as regras que o caso pede: as dos assuntos perguntados e as que o dado liga."""
    a = f.assuntos
    nao_reconhecida = f.tipo_caso == "compra_nao_reconhecida"
    decisoes: list[Decisao] = []

    if "prazo_contestacao" in a or (nao_reconhecida and f.data_compra):
        decisoes.append(prazo_contestacao(f.data_compra, hoje))
    if "credito_provisorio" in a or (nao_reconhecida and f.valor is not None):
        decisoes.append(credito_provisorio(f.valor, f.data_compra, hoje))
    consultou_contestacao = f.contestacao or f.protocolo_nao_encontrado
    if f.contestacao:
        decisoes.append(prazo_analise_contestacao(f.contestacao, hoje))
    elif f.protocolo_nao_encontrado:
        decisoes.append(contestacao_nao_encontrada(f.protocolo_nao_encontrado))
    elif "status_contestacao" in a and f.consultou_sistemas:
        decisoes.append(protocolo_faltando())
    if not consultou_contestacao and (
        "prazo_resposta_contestacao" in a or (nao_reconhecida and f.exterior is not None)
    ):
        decisoes.append(prazo_resposta_contestacao(f.exterior))
    if nao_reconhecida and f.cartao_com_cliente is False:
        decisoes.append(cartao_fora_do_cliente())

    if f.cartao:
        decisoes.append(situacao_cartao(f.cartao))
    elif f.cartao_nao_encontrado:
        decisoes.append(cartao_nao_encontrado(f.cartao_nao_encontrado))
    perda_roubo = f.tipo_caso == "perda_roubo_clonagem"
    momento_da_compra = (f.horas_antes_do_bloqueio, f.compra_depois_do_bloqueio)
    if "compras_antes_do_bloqueio" in a or any(m is not None for m in momento_da_compra):
        decisoes.append(
            responsabilidade_compras(
                f.horas_antes_do_bloqueio, f.compra_depois_do_bloqueio, f.compartilhou_senha
            )
        )
    if "segunda_via" in a or (perda_roubo and f.motivo_bloqueio):
        decisoes.append(segunda_via(f.motivo_bloqueio))
    if "cartao_provisorio" in a:
        decisoes.append(cartao_provisorio())
    if "desbloqueio" in a:
        decisoes.append(desbloqueio())

    entrega = f.tipo_caso == "produto_nao_entregue"
    if "abrir_disputa" in a or (entrega and f.data_prevista_entrega):
        decisoes.append(prazo_disputa(f.data_prevista_entrega, hoje))
    if "abrir_disputa" in a:
        decisoes.append(comprovante_loja(f.comprovante_contato_loja))
    if "credito_disputa" in a:
        decisoes.append(credito_disputa())

    if "prazo_estorno" in a:
        decisoes.append(prazo_estorno())
    if "cobranca_em_dobro" in a:
        decisoes.append(cobranca_em_dobro())

    if "novo_pedido_limite" in a or f.data_recusa_limite:
        decisoes.append(novo_pedido_limite(f.data_recusa_limite, hoje))
    if "resposta_aumento_limite" in a:
        decisoes.append(resposta_aumento_limite())
    if "limite_apos_pagamento" in a:
        decisoes.append(limite_apos_pagamento())
    if "reducao_limite" in a:
        decisoes.append(reducao_limite())
    if "limite_online" in a:
        decisoes.append(limite_online())
    return decisoes
