"""Cinco pares tabela/gráfico com dados incorporados do mesmo snapshot."""

import json


def montar_visoes(painel):
    indicador = json.loads(painel.snapshot_json)
    tempos = [dict(categoria=linha["categoria"], tempo=tipo, **linha[tipo])
              for linha in indicador["tempos_por_servico"] for tipo in ("total", "ativo")]
    decisoes = [dict(decisao=l["decisao"] or "sem_decisao", quantidade=l["quantidade"])
                for l in indicador["decisoes_individuais"]]
    definicoes = [
        ("volume_por_dia", indicador["volume_por_dia"], "line", {
            "x": {"field": "dia", "type": "temporal", "title": "Dia de abertura (America/Cuiaba)"},
            "y": {"field": "quantidade", "type": "quantitative", "title": "Protocolos distintos"}}),
        ("servico_por_situacao", indicador["servico_por_situacao"], "bar", {
            "x": {"field": "categoria", "type": "nominal", "title": "Serviço"},
            "y": {"field": "quantidade", "type": "quantitative", "title": "Protocolos distintos"},
            "color": {"field": "situacao", "type": "nominal", "title": "Situação no corte"}}),
        ("pendencias_por_motivo", indicador["pendencias_por_motivo"], "bar", {
            "y": {"field": "motivo", "type": "nominal", "title": "Motivo"},
            "x": {"field": "quantidade", "type": "quantitative", "title": "Pendências abertas"}}),
        ("decisoes_individuais", decisoes, "bar", {
            "x": {"field": "decisao", "type": "nominal", "title": "Última decisão individual"},
            "y": {"field": "quantidade", "type": "quantitative", "title": "Protocolos distintos"}}),
        ("tempos_por_servico", tempos, "bar", {
            "x": {"field": "categoria", "type": "nominal", "title": "Serviço"},
            "xOffset": {"field": "tempo", "type": "nominal"},
            "y": {"field": "valor", "type": "quantitative", "title": "Mediana (minutos)"},
            "color": {"field": "tempo", "type": "nominal", "title": "Tempo"}}),
    ]
    visoes = []
    for nome, tabela, marca, codificacao in definicoes:
        grafico = {"$schema": "https://vega.github.io/schema/vega-lite/v5.json", "mark": marca,
                   "data": {"values": tabela}, "encoding": codificacao,
                   "usermeta": {"versao_dados": indicador["versao_dados"], "recorte": indicador["recorte"]}}
        if nome == "tempos_por_servico":
            grafico["transform"] = [{"filter": "datum.valor != null"}]
        visoes.append(dict(id=nome, tabela=tabela, grafico=grafico))
    return dict(indicadores=indicador, visoes=visoes,
                exclusoes=[dict(categoria=c, motivo=m, quantidade=n) for c, m, n in painel.exclusoes])
