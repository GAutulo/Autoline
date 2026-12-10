"""Arquivo de projeto do Autoline (``.autoline``): tudo o que é preciso pra
reabrir um modelo e só alterar — tipo de caixa e medidas (com os trechos
digitados à mão), cores da legenda, a faca (calculada ou editada, com o
estilo/dobras de onde veio), os objetos do Layout e o papelão/ângulos do 3D.

É um JSON (UTF-8) com as imagens e os logotipos DENTRO do arquivo: dá pra
salvar na pasta do cliente, copiar pra outro computador ou mandar por e-mail
sem perder nada (o caminho original do logo não precisa mais existir).

Formato (versão 1)::

    {"formato": "autoline", "versao": 1, "salvo_em": "...",
     "caixa": {...}, "cores": [...], "faca": {...}, "dobras_3d": {...},
     "papelao_mm": 0.3, "elementos": [...], "arquivos": {id: {...}}}

Cada elemento tem ``tipo`` (o nome da classe), a geometria comum (tamanho,
posição, rotação, painel, espelho, ordem) e os campos do tipo. Um tipo que
uma versão antiga não conhece é pulado (com aviso), não derruba a abertura.
"""

from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QStandardPaths

from ..conversao_cinta import cla_das_faixas
from ..models import CorImpressao, FuroCinta, LinhaDesenho, TipoCaixa, TipoLinha
from .mockup_acabamento import ElementoAcabamento, TipoAcabamento
from .mockup_callout import ElementoCallout
from .mockup_checklist import ElementoChecklistCores
from .mockup_cota import ElementoCota
from .mockup_cota_angular import ElementoCotaAngular
from .mockup_curva import ElementoCurva, No, SubCaminho
from .mockup_formas import ElementoElipse, ElementoLinha, ElementoPoligono, ElementoRetangulo
from .mockup_imagem import ElementoImagem
from .mockup_itens import ElementoMockup, GrupoMockup
from .mockup_logo import ElementoLogoVetorial
from .mockup_simbolos import ElementoSimbolo, TipoSimbolo
from .mockup_tabela import ElementoTabela
from .mockup_texto import ElementoTexto

EXTENSAO = ".autoline"
FILTRO = "Projeto do Autoline (*.autoline)"
VERSAO = 1


class ErroProjeto(ValueError):
    """Arquivo que não é projeto do Autoline, ou de uma versão mais nova."""


# ── Peças pequenas ───────────────────────────────────────────────────
def _cor(c: CorImpressao | None) -> dict | None:
    return None if c is None else {"nome": c.nome, "r": c.r, "g": c.g, "b": c.b}


def _cor_de(d: dict | None) -> CorImpressao | None:
    return None if not d else CorImpressao(nome=d["nome"], r=int(d["r"]), g=int(d["g"]), b=int(d["b"]))


def _ponto(q: QPointF) -> list[float]:
    return [q.x(), q.y()]


def _ponto_de(v) -> QPointF:
    return QPointF(float(v[0]), float(v[1]))


def pasta_arquivos_extraidos() -> Path:
    """Onde os logotipos/imagens de um projeto aberto viram arquivo de novo
    (os elementos trabalham com caminho) — um por conteúdo, reaproveitado."""
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    return Path(base) / "arquivos_de_projetos"


class _Arquivos:
    """Os arquivos embutidos (SVG em texto, imagem em base64), por id = hash."""

    def __init__(self, dados: dict | None = None) -> None:
        self.dados: dict[str, dict] = dict(dados or {})

    def guardar_texto(self, texto: str, extensao: str) -> str:
        chave = hashlib.sha1(texto.encode("utf-8")).hexdigest()[:16]
        self.dados.setdefault(chave, {"extensao": extensao, "texto": texto})
        return chave

    def guardar_binario(self, bruto: bytes, extensao: str) -> str:
        chave = hashlib.sha1(bruto).hexdigest()[:16]
        self.dados.setdefault(chave, {"extensao": extensao, "base64": base64.b64encode(bruto).decode("ascii")})
        return chave

    def caminho(self, chave: str) -> str:
        item = self.dados[chave]
        pasta = pasta_arquivos_extraidos()
        pasta.mkdir(parents=True, exist_ok=True)
        destino = pasta / f"{chave}{item['extensao']}"
        if not destino.is_file():
            if "texto" in item:
                destino.write_text(item["texto"], encoding="utf-8")
            else:
                destino.write_bytes(base64.b64decode(item["base64"]))
        return str(destino)


# ── Elementos ────────────────────────────────────────────────────────
def _geometria(el: ElementoMockup) -> dict:
    return {
        "largura": el.largura,
        "altura": el.altura,
        "pos": _ponto(el.pos()),
        "rotacao": el.rotation(),
        "painel": el.painel_id,
        "proporcao_travada": el.proporcao_travada,
        "espelho": [el._espelho_h, el._espelho_v],
        "z": el.zValue(),
        "visivel": el.isVisible(),
    }


def _aplicar_geometria(el: ElementoMockup, g: dict, tamanho: bool = True) -> None:
    if tamanho:
        el.definir_tamanho(float(g["largura"]), float(g["altura"]))
    el.setPos(_ponto_de(g["pos"]))
    el.setRotation(float(g.get("rotacao", 0.0)))
    el.definir_painel(g.get("painel"))
    el.definir_proporcao_travada(bool(g.get("proporcao_travada", False)))
    esp = g.get("espelho", [False, False])
    el.definir_espelho(bool(esp[0]), bool(esp[1]))
    el.setZValue(float(g.get("z", 0.0)))
    el.setVisible(bool(g.get("visivel", True)))


def _forma(el) -> dict:
    return {"cor": _cor(el.cor_tinta), "preenchido": getattr(el, "preenchido", False), "traco": el.largura_traco}


def elemento_para_dict(el: ElementoMockup, arquivos: _Arquivos) -> dict | None:
    d: dict = {"tipo": type(el).__name__, "geometria": _geometria(el)}
    if isinstance(el, GrupoMockup):
        d["elementos"] = [x for x in (elemento_para_dict(f, arquivos) for f in el.elementos) if x is not None]
    elif isinstance(el, ElementoTexto):
        d.update(
            texto=el.texto, fonte=el.fonte_familia, negrito=el.negrito, cor=_cor(el.cor_tinta), alinhamento=el.alinhamento,
            espaco_letras=el.espaco_letras, espaco_linhas=el.espaco_linhas,
        )
    elif isinstance(el, ElementoChecklistCores):
        d.update(
            variantes=el.variantes, fonte=el.fonte_familia, negrito=el.negrito, cor=_cor(el.cor_tinta),
            tamanho_pt=el.tamanho_pt, disposicao=el.disposicao, largura_letra=el.largura_letra,
            espaco_letras=el.espaco_letras, espaco_linhas=el.espaco_linhas, traco_relativo=el._traco_relativo,
        )
    elif isinstance(el, (ElementoRetangulo, ElementoElipse)):
        d.update(_forma(el))
    elif isinstance(el, ElementoPoligono):
        d.update(_forma(el), lados=el.lados)
    elif isinstance(el, ElementoLinha):
        d.update(cor=_cor(el.cor_tinta), traco=el.largura_traco)
    elif isinstance(el, ElementoCurva):
        d.update(
            _forma(el),
            base=[el._base_l, el._base_a],
            subcaminhos=[
                {
                    "fechado": s.fechado,
                    "nos": [[_ponto(n.p), _ponto(n.entrada), _ponto(n.saida), n.suave] for n in s.nos],
                }
                for s in el.subcaminhos
            ],
        )
    elif isinstance(el, ElementoCota):
        d.update(
            ya=el._ya, yb=el._yb, tipo_cota=el._tipo, cor=_cor(el.cor_tinta), altura_texto=el._altura_texto,
            unidade=el.unidade, texto_proprio=el.texto_proprio,
        )
    elif isinstance(el, ElementoCotaAngular):
        d.update(
            v=_ponto(el._v), a=_ponto(el._a), b=_ponto(el._b), raio=el._raio, base=[el._base_l, el._base_a],
            cor=_cor(el.cor_tinta), altura_texto=el._altura_texto,
        )
    elif isinstance(el, ElementoCallout):
        d.update(texto=el.texto, cor=_cor(el.cor_tinta))
    elif isinstance(el, ElementoTabela):
        d.update(
            linhas=el.linhas, colunas=el.colunas, celulas=el.celulas, cor=_cor(el.cor_tinta),
            fonte=el.fonte_familia, altura_letra=el.altura_letra_mm, largura_letra=el.largura_letra,
        )
    elif isinstance(el, ElementoAcabamento):
        d.update(acabamento=el.tipo.name)
    elif isinstance(el, ElementoSimbolo):
        d.update(simbolo=el.tipo.name, cor=_cor(el.cor_tinta))
    elif isinstance(el, ElementoLogoVetorial):
        d.update(
            arquivo=arquivos.guardar_texto(el._conteudo_original, ".svg"),
            nome_arquivo=getattr(el, "nome_original", None) or Path(el.caminho_arquivo).name,
            mapa_cores=el.mapa_cores,
            tinta_unica=_cor(el.tinta_unica),
        )
    elif isinstance(el, ElementoImagem):
        d.update(
            arquivo=arquivos.guardar_binario(_bytes_da_imagem(el), ".png"),
            nome_arquivo=getattr(el, "nome_original", None) or Path(el.caminho_arquivo).name,
        )
    else:
        return None
    return d


def _bytes_da_imagem(el: ElementoImagem) -> bytes:
    caminho = Path(el.caminho_arquivo)
    if caminho.is_file():
        return caminho.read_bytes()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    el._pixmap.save(buffer, "PNG")
    return bytes(buffer.data())


def elemento_de_dict(d: dict, arquivos: _Arquivos) -> ElementoMockup | None:
    """O elemento pronto (ainda fora da cena), ou None se o tipo é
    desconhecido. Grupo: devolve um dict com os filhos pra montar na cena."""
    tipo = d.get("tipo")
    g = d["geometria"]
    cor = _cor_de(d.get("cor"))
    if tipo == "ElementoTexto":
        el = ElementoTexto(texto=d["texto"], fonte_familia=d["fonte"], negrito=d["negrito"], cor_tinta=cor)
        el.definir_alinhamento(d.get("alinhamento", "esquerda"))
        el._espaco_letras = float(d.get("espaco_letras", 0.0))
        el._espaco_linhas = float(d.get("espaco_linhas", 1.0))
    elif tipo == "ElementoChecklistCores":
        el = ElementoChecklistCores(
            variantes=d["variantes"], fonte_familia=d["fonte"], cor_tinta=cor, tamanho_pt=d["tamanho_pt"],
            negrito=d["negrito"], disposicao=d["disposicao"], largura_letra=d.get("largura_letra", 1.0),
        )
        el._espaco_letras = float(d.get("espaco_letras", 0.0))
        el._espaco_linhas = float(d.get("espaco_linhas", 1.0))
        if "traco_relativo" in d:
            el._traco_relativo = float(d["traco_relativo"])
    elif tipo == "ElementoRetangulo":
        el = ElementoRetangulo(cor_tinta=cor, preenchido=d["preenchido"], largura_traco=d["traco"])
    elif tipo == "ElementoElipse":
        el = ElementoElipse(cor_tinta=cor, preenchido=d["preenchido"], largura_traco=d["traco"])
    elif tipo == "ElementoPoligono":
        el = ElementoPoligono(lados=d["lados"], cor_tinta=cor, preenchido=d["preenchido"], largura_traco=d["traco"])
    elif tipo == "ElementoLinha":
        el = ElementoLinha(cor_tinta=cor, largura_traco=d["traco"])
    elif tipo == "ElementoCurva":
        subs = [
            SubCaminho(
                nos=[No(_ponto_de(p), _ponto_de(e), _ponto_de(s), bool(suave)) for p, e, s, suave in sub["nos"]],
                fechado=bool(sub["fechado"]),
            )
            for sub in d["subcaminhos"]
        ]
        el = ElementoCurva(subs, cor, d["preenchido"], d["traco"])
        el._base_l, el._base_a = float(d["base"][0]), float(d["base"][1])
    elif tipo == "ElementoCota":
        el = ElementoCota(
            largura=float(g["largura"]), ya=d["ya"], yb=d["yb"], tipo=d["tipo_cota"], cor_tinta=cor,
            altura_texto=d["altura_texto"],
        )
        el.definir_unidade(d.get("unidade", "cm"))  # projeto antigo sem unidade: cm
        el.definir_texto_proprio(d.get("texto_proprio", ""))
    elif tipo == "ElementoCotaAngular":
        v, a, b = _ponto_de(d["v"]), _ponto_de(d["a"]), _ponto_de(d["b"])
        el = ElementoCotaAngular(v, a, b, d["raio"], cor, d["altura_texto"])
        el._v, el._a, el._b = v, a, b
        el._base_l, el._base_a = float(d["base"][0]), float(d["base"][1])
    elif tipo == "ElementoCallout":
        el = ElementoCallout(texto=d["texto"], cor_tinta=cor)
    elif tipo == "ElementoTabela":
        el = ElementoTabela(
            linhas=d["linhas"], colunas=d["colunas"], celulas=d["celulas"], cor_tinta=cor,
            fonte_familia=d.get("fonte", ""), altura_letra_mm=d.get("altura_letra"),
            largura_letra=d.get("largura_letra", 1.0),
        )
    elif tipo == "ElementoAcabamento":
        el = ElementoAcabamento(tipo=TipoAcabamento[d["acabamento"]])
    elif tipo == "ElementoSimbolo":
        el = ElementoSimbolo(tipo=TipoSimbolo[d["simbolo"]], cor_tinta=cor)
    elif tipo == "ElementoLogoVetorial":
        el = ElementoLogoVetorial(arquivos.caminho(d["arquivo"]))
        tinta = _cor_de(d.get("tinta_unica"))
        if tinta is not None:
            el.pintar_numa_tinta(tinta)
        elif d.get("mapa_cores"):
            el.definir_mapa_cores(d["mapa_cores"])
    elif tipo == "ElementoImagem":
        el = ElementoImagem(arquivos.caminho(d["arquivo"]))
    else:
        return None
    if d.get("nome_arquivo"):
        el.nome_original = d["nome_arquivo"]  # o arquivo agora é a cópia extraída do projeto
    _aplicar_geometria(el, g)
    return el


# ── Desfazer de propriedades (cor, fonte, letra...) ──────────────────
_ARQUIVOS_DESFAZER = _Arquivos()  # logos/imagens das fotos de desfazer (por conteúdo, sem repetir)
_NAO_COPIAR: set[str] | None = None
_ESTADO_DE_EDICAO = {
    "_editando", "_cursor", "_ancora", "_estado_antes", "_recem_criado", "_cursor_visivel", "_piscar",
    "ao_terminar_edicao", "_pt_no_inicio_arrasto",
}


def foto_elemento(el: ElementoMockup) -> dict | None:
    """Tudo o que define o objeto (propriedades + geometria), pra desfazer."""
    if isinstance(el, GrupoMockup):
        return None
    return elemento_para_dict(el, _ARQUIVOS_DESFAZER)


def aplicar_foto(el: ElementoMockup, foto: dict) -> None:
    """Volta o MESMO objeto (não um novo: os outros passos de desfazer apontam
    pra ele) pro estado da foto: monta um objeto igual à foto e copia dele os
    dados próprios do tipo; o maquinário comum (alças, arrasto, ligações com o
    canvas) não é tocado."""
    global _NAO_COPIAR
    if _NAO_COPIAR is None:
        _NAO_COPIAR = set(vars(ElementoRetangulo())) - {"_cor_tinta", "_preenchido", "_largura_traco"}
    modelo = elemento_de_dict(foto, _ARQUIVOS_DESFAZER)
    if modelo is None:
        return
    el.prepareGeometryChange()
    for nome, valor in vars(modelo).items():
        if nome in _NAO_COPIAR or nome in _ESTADO_DE_EDICAO or callable(valor):
            continue
        setattr(el, nome, valor)
    _aplicar_geometria(el, foto["geometria"], tamanho=False)
    el._largura, el._altura = modelo._largura, modelo._altura
    el.setTransformOriginPoint(el._largura / 2, el._altura / 2)
    el.update()
    el.geometria_alterada.emit()


# ── Janela inteira ───────────────────────────────────────────────────
def _linha(l: LinhaDesenho) -> list:
    return [l.x1, l.y1, l.x2, l.y2, l.tipo.name, l.bojo]


def _linha_de(v) -> LinhaDesenho:
    return LinhaDesenho(float(v[0]), float(v[1]), float(v[2]), float(v[3]), TipoLinha[v[4]], float(v[5]))


def estado_da_janela(janela, com_arquivos: bool = True) -> dict:
    canvas = janela.canvas
    arquivos = _Arquivos()

    def trechos(linha) -> list[float]:
        return [spin.value() if tocado else 0.0 for spin, tocado in zip(linha._spins, linha._tocados)]

    dobras_estilo = getattr(janela, "_dobras_estilo", None)
    base_estilo = getattr(janela, "_base_estilo", None)
    estilo_atual = getattr(janela, "_estilo_atual", None)
    elementos = []
    for el in sorted(canvas.elementos_mockup, key=lambda e: e.zValue()):
        d = elemento_para_dict(el, arquivos)
        if d is not None:
            elementos.append(d)
    dados = {
        "formato": "autoline",
        "versao": VERSAO,
        "salvo_em": _dt.datetime.now().isoformat(timespec="seconds"),
        "caixa": {
            "tipo": janela.combo_tipo.currentData().name,
            "comprimento": janela.spin_comprimento.value(),
            "largura": janela.spin_largura.value(),
            "altura": janela.spin_altura.value(),
            "impressora": trechos(janela.linha_impressora),
            "riscador": trechos(janela.linha_riscador),
            "cinta": {
                "recuo": janela.spin_recuo.value(),
                "faixas_recuadas": [i for i, c in enumerate(janela.checks_faixa_recuada, start=1) if c.isChecked()],
                "faixas_zeradas": janela.linha_riscador.zerados() if janela.combo_tipo.currentData() == TipoCaixa.CINTA else [],
                "furos": [
                    [f.faixa, f.borda, f.distancia, f.largura, f.altura, f.raio] for f in janela._furos_cinta()
                ],
            },
        },
        "cores": [nome for nome, (chip, _rgb) in janela._chips_cor.items() if chip.isChecked()],
        # Tom de cada tinta marcada: uma tinta criada noutro computador volta junto.
        "cores_rgb": {nome: list(rgb) for nome, (chip, rgb) in janela._chips_cor.items() if chip.isChecked()},
        "observacao": janela.campo_observacao.toPlainText(),
        "faca": {
            "editada": canvas.faca_editada,
            "linhas": [_linha(l) for l in canvas.linhas_faca()] if canvas.faca_editada else [],
            "pagina_pela_faca": bool(getattr(canvas, "_pagina_pela_faca", False)),
            "do_zero": bool(getattr(janela, "_faca_do_zero", False)),
            "estilo": [estilo_atual[0], estilo_atual[1]] if estilo_atual else None,
            "dobras_estilo": [
                [d.x1, d.y1, d.x2, d.y2, d.angulo, d.inicio, d.fim] for d in dobras_estilo
            ] if dobras_estilo else None,
            "base_estilo": list(base_estilo) if base_estilo else None,
        },
        "dobras_3d": {
            "angulos": {str(k): v for k, v in (getattr(janela, "_angulos_dobra", None) or {}).items()},
            "face_base": getattr(janela, "_face_base_3d", None),
        },
        "papelao_mm": janela.visualizacao_3d.vista.espessura,
        "elementos": elementos,
        "aprovacao": dict(getattr(janela, "_aprovacao", {}) or {}),
    }
    if com_arquivos:
        dados["arquivos"] = arquivos.dados
    else:
        dados["arquivos"] = sorted(arquivos.dados)  # só os ids (pra comparar se mudou)
        dados.pop("salvo_em")
    return dados


# ── Recuperação (cópia automática) ──────────────────────────────────
INTERVALO_RECUPERACAO_MS = 2 * 60 * 1000


def pasta_recuperacao() -> Path:
    base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    return Path(base) / "recuperacao"


def salvar_recuperacao(janela, caminho_original: str | None) -> Path:
    """Cópia do projeto aberto na pasta de recuperação (uma só, sobrescrita),
    com o caminho do arquivo de verdade dentro — pra voltar pro lugar certo."""
    pasta = pasta_recuperacao()
    pasta.mkdir(parents=True, exist_ok=True)
    dados = estado_da_janela(janela)
    dados["recuperacao"] = {"caminho_original": caminho_original}
    destino = pasta / f"recuperacao{EXTENSAO}"
    temporario = destino.with_name(destino.name + ".salvando")
    temporario.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    temporario.replace(destino)
    return destino


def recuperacao_pendente() -> Path | None:
    destino = pasta_recuperacao() / f"recuperacao{EXTENSAO}"
    return destino if destino.is_file() else None


def apagar_recuperacao() -> None:
    destino = pasta_recuperacao() / f"recuperacao{EXTENSAO}"
    destino.unlink(missing_ok=True)


def assinatura(janela) -> str:
    """Resumo do estado (sem o conteúdo dos arquivos embutidos): igual ao
    do último salvar = nada a salvar."""
    return hashlib.sha1(json.dumps(estado_da_janela(janela, com_arquivos=False), sort_keys=True).encode()).hexdigest()


LADO_MINIATURA = 512


def miniatura_png(janela, lado: int = LADO_MINIATURA) -> bytes | None:
    """O layout (faca + arte) num PNG de até `lado` px, fundo branco — a
    prévia do projeto (no Autoline e no ícone do arquivo no Explorer)."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter

    from .exportacao import _PenasExportacao, _SelecaoOculta
    from .mockup_itens import cache_desligado

    layout = janela.canvas.layout_efetivo
    if layout is None or layout.largura_total <= 0 or layout.altura_total <= 0:
        return None
    fonte = QRectF(0.0, 0.0, layout.largura_total, layout.altura_total).adjusted(-2, -2, 2, 2)
    escala = lado / max(fonte.width(), fonte.height())
    largura, altura = max(1, round(fonte.width() * escala)), max(1, round(fonte.height() * escala))
    imagem = QImage(largura, altura, QImage.Format.Format_RGB32)
    imagem.fill(QColor(255, 255, 255))
    cena = janela.canvas.cena
    selecao = _SelecaoOculta(cena)
    penas = _PenasExportacao(cena, fator=max(1.0, 1.2 / escala / 0.3528))  # traço visível na miniatura
    sem_cache = cache_desligado(cena)
    sem_cache.__enter__()
    try:
        p = QPainter(imagem)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        cena.render(p, QRectF(0, 0, largura, altura), fonte, Qt.AspectRatioMode.KeepAspectRatio)
        p.end()
    finally:
        sem_cache.__exit__(None, None, None)
        penas.restaurar()
        selecao.restaurar()
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    imagem.save(buffer, "PNG")
    return bytes(buffer.data())


def ler_miniatura(caminho: str | Path):
    """A miniatura guardada no projeto (QImage) sem ler o arquivo inteiro —
    ela fica logo no começo dele. None se não tiver (projeto antigo)."""
    from PySide6.QtGui import QImage

    try:
        with open(caminho, "rb") as arquivo:
            inicio = arquivo.read(2_000_000)
    except OSError:
        return None
    marca = b'"miniatura": "'
    i = inicio.find(marca)
    if i < 0:
        return None
    j = inicio.find(b'"', i + len(marca))
    if j < 0:
        return None
    try:
        dados = base64.b64decode(inicio[i + len(marca) : j])
    except ValueError:
        return None
    imagem = QImage()
    return imagem if imagem.loadFromData(dados, "PNG") else None


def salvar(janela, caminho: str | Path) -> Path:
    caminho = Path(caminho)
    if caminho.suffix.lower() != EXTENSAO:
        caminho = caminho.with_name(caminho.name + EXTENSAO)
    estado = estado_da_janela(janela)
    png = miniatura_png(janela)
    if png:
        # Logo depois do formato/versão: o ícone do Explorer e o "Abrir
        # recente" leem só o começo do arquivo.
        primeiro = {k: estado.pop(k) for k in ("formato", "versao")}
        estado = {**primeiro, "miniatura": base64.b64encode(png).decode("ascii"), **estado}
    texto = json.dumps(estado, ensure_ascii=False, indent=1)
    temporario = caminho.with_name(caminho.name + ".salvando")
    temporario.write_text(texto, encoding="utf-8")
    temporario.replace(caminho)  # nunca deixa o arquivo pela metade se algo falhar no meio
    return caminho


def ler(caminho: str | Path) -> dict:
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ErroProjeto(f"Não consegui ler o arquivo:\n{exc}") from exc
    if not isinstance(dados, dict) or dados.get("formato") != "autoline":
        raise ErroProjeto("Esse arquivo não é um projeto do Autoline.")
    if int(dados.get("versao", 0)) > VERSAO:
        raise ErroProjeto("Esse projeto foi salvo numa versão mais nova do Autoline. Atualize o programa pra abrir.")
    return dados


def _cinta_de(cinta: dict, avisos: list[str]) -> tuple[tuple[int, ...], list[FuroCinta]]:
    """Faixas recuadas e furos da cinta; o que vier estragado fica de fora
    (com aviso) em vez de interromper a abertura do projeto."""
    recuadas = tuple(i for i in cinta.get("faixas_recuadas", []) if isinstance(i, int) and 1 <= i <= 5)
    furos = []
    for numero, f in enumerate(cinta.get("furos", []), start=1):
        try:
            furos.append(FuroCinta(int(f[0]), "esquerda" if f[1] == "esquerda" else "direita", *map(float, f[2:6])))
        except (TypeError, ValueError, IndexError):
            avisos.append(f"Cinta: o furo {numero} veio incompleto no arquivo e ficou de fora.")
    return recuadas, furos


def _cinta_em_c_l_a(caixa: dict) -> dict:
    """Cinta gravada antes do C × L × A: só valia o digitado (largura na
    impressora ou em C, faixas no riscador; sem faixas, a altura)."""
    cinta = caixa.get("cinta") or {}
    if caixa["tipo"] != TipoCaixa.CINTA.name or "faixas_zeradas" in cinta:
        return caixa
    riscador = [float(v) for v in caixa["riscador"]]
    if not any(v > 0 for v in riscador):
        riscador[0] = float(caixa["altura"])
    largura, altura = cla_das_faixas([v for v in riscador if v > 0])
    return {
        **caixa,
        "comprimento": float(caixa["impressora"][0]) or float(caixa["comprimento"]),
        "largura": largura,
        "altura": altura,
        "impressora": [0.0] * len(caixa["impressora"]),
        "riscador": riscador,
        "cinta": {**cinta, "faixas_zeradas": [n for n, v in enumerate(riscador, start=1) if v <= 0]},
    }


def aplicar_na_janela(janela, dados: dict) -> list[str]:
    """Troca o projeto aberto pelo do arquivo. Devolve avisos (ex.: objeto
    de tipo desconhecido, pulado)."""
    avisos: list[str] = []
    canvas = janela.canvas
    caixa = _cinta_em_c_l_a(dados["caixa"])

    # Limpa o projeto atual.
    for el in list(canvas.elementos_mockup):
        canvas._retirar_elemento(el)
    canvas.definir_layout(None)
    canvas._linhas_editadas = None
    canvas._altura_cotas = None

    # Caixa e medidas (sem recalcular a cada campo).
    controles = [janela.combo_tipo, janela.spin_comprimento, janela.spin_largura, janela.spin_altura]
    for c in controles:
        c.blockSignals(True)
    try:
        janela.combo_tipo.setCurrentIndex(max(0, janela.combo_tipo.findData(TipoCaixa[caixa["tipo"]])))
        janela.spin_comprimento.setValue(float(caixa["comprimento"]))
        janela.spin_largura.setValue(float(caixa["largura"]))
        janela.spin_altura.setValue(float(caixa["altura"]))
    finally:
        for c in controles:
            c.blockSignals(False)
    # Cinta (projeto antigo não tem: volta sem recuo e sem furos).
    cinta = caixa.get("cinta") or {}
    recuadas, furos = _cinta_de(cinta, avisos)
    janela.definir_cinta(recuadas, furos, float(cinta.get("recuo", 0.0)))
    janela._ao_trocar_tipo()  # rótulos/trechos do tipo + recalcula
    for linha, valores in ((janela.linha_impressora, caixa["impressora"]), (janela.linha_riscador, caixa["riscador"])):
        linha.definir_valores_manuais(valores)
    janela.linha_riscador.definir_zerados(cinta.get("faixas_zeradas", []))
    ativas = set(dados.get("cores", []))
    faltando = [(n, tuple(rgb)) for n, rgb in (dados.get("cores_rgb") or {}).items() if n not in janela._chips_cor]
    if faltando:
        from . import configuracoes as _config

        _config.definir_cores_personalizadas(_config.cores_personalizadas() + faltando)
        janela._montar_chips_cores()
    for nome, (chip, _rgb) in janela._chips_cor.items():
        chip.blockSignals(True)
        chip.setChecked(nome in ativas)
        chip.blockSignals(False)
        janela._repintar_chip_cor(chip, _rgb, nome in ativas)
    janela.campo_observacao.blockSignals(True)  # o _recalcular logo abaixo leva o texto
    janela.campo_observacao.setPlainText(str(dados.get("observacao", "")))  # projeto antigo: sem
    janela.campo_observacao.blockSignals(False)
    janela._recalcular()

    # Faca.
    faca = dados.get("faca", {})
    janela._faca_do_zero = bool(faca.get("do_zero", False))
    estilo = faca.get("estilo")
    janela._estilo_atual = (estilo[0], dict(estilo[1])) if estilo else None
    from ..estilos import DobraDoEstilo as _Dobra

    janela._dobras_estilo = [_Dobra(*map(float, d[:5]), float(d[5]), float(d[6])) for d in faca["dobras_estilo"]] if faca.get("dobras_estilo") else None
    janela._base_estilo = tuple(faca["base_estilo"]) if faca.get("base_estilo") else None
    if faca.get("editada"):
        canvas._definir_linhas_editadas([_linha_de(v) for v in faca["linhas"]])
        canvas.definir_pagina_pela_faca(bool(faca.get("pagina_pela_faca", False)))
    else:
        canvas._definir_linhas_editadas(None)
    janela._assinatura_faca_3d = (
        tuple((l.x1, l.y1, l.x2, l.y2, l.tipo, l.bojo) for l in canvas.linhas_faca()) if canvas.faca_editada else None
    )

    # Objetos do Layout.
    arquivos = _Arquivos(dados.get("arquivos"))
    for d in dados.get("elementos", []):
        el = _montar_na_cena(canvas, d, arquivos, avisos)
        del el

    # Unidade das próximas cotas: a que o projeto já usa (senão, cm).
    unidades = [el.unidade for el in canvas.elementos_mockup if isinstance(el, ElementoCota)]
    canvas.unidade_cotas = max(set(unidades), key=unidades.count) if unidades else "cm"
    combo = getattr(janela, "combo_unidade_cotas", None)
    if combo is not None:
        combo.blockSignals(True)
        combo.setCurrentText(canvas.unidade_cotas)
        combo.blockSignals(False)

    # Folha de aprovação (cliente, referência, código e datas).
    janela._aprovacao = dict(dados.get("aprovacao") or {})

    # 3D.
    dobras = dados.get("dobras_3d", {})
    janela._angulos_dobra = {int(k): float(v) for k, v in dobras.get("angulos", {}).items()}
    janela._face_base_3d = dobras.get("face_base")
    if "papelao_mm" in dados:
        janela.visualizacao_3d.definir_espessura(float(dados["papelao_mm"]))
    janela._atualizar_modelo_3d()

    canvas.pilha_desfazer.clear()
    canvas.ajustar_a_tela()
    return avisos


def _montar_na_cena(canvas, d: dict, arquivos: _Arquivos, avisos: list[str]):
    el = _criar_na_cena(canvas, d, arquivos, avisos, QPointF(0.0, 0.0))
    if el is not None:
        canvas._registrar_elemento_mockup(el)
    return el


def _criar_na_cena(canvas, d: dict, arquivos: _Arquivos, avisos: list[str], origem: QPointF):
    """O elemento já na cena (sem cadastrar no canvas: filho de grupo não é
    cadastrado, como no `agrupar_selecionados`). `origem` = posição do
    grupo-pai (os filhos são salvos em coordenadas do grupo)."""
    if d.get("tipo") == "GrupoMockup":
        g = d["geometria"]
        pos_grupo = origem + _ponto_de(g["pos"])
        pares = [(_criar_na_cena(canvas, x, arquivos, avisos, pos_grupo), x) for x in d.get("elementos", [])]
        pares = [(f, x) for f, x in pares if f is not None]
        if not pares:
            return None
        grupo = GrupoMockup([f for f, _x in pares])
        # Reposiciona exatamente como estava (o agrupar acha a caixa pelos
        # filhos) — inclusive o tamanho: é dele que sai o centro de giro, e um
        # grupo girado com outra caixa abria com tudo deslocado.
        grupo.setPos(pos_grupo)
        for f, x in pares:
            f.setPos(_ponto_de(x["geometria"]["pos"]))
        grupo.prepareGeometryChange()
        grupo._largura, grupo._altura = float(g["largura"]), float(g["altura"])
        grupo.setTransformOriginPoint(grupo._largura / 2, grupo._altura / 2)
        grupo.setRotation(float(g.get("rotacao", 0.0)))
        grupo.definir_painel(g.get("painel"))
        grupo.setZValue(float(g.get("z", 0.0)))
        return grupo
    try:
        el = elemento_de_dict(d, arquivos)
    except (KeyError, ValueError, TypeError) as exc:
        avisos.append(f"Um objeto ({d.get('tipo', '?')}) não abriu: {exc}")
        return None
    if el is None:
        avisos.append(f"Tipo de objeto desconhecido, pulado: {d.get('tipo', '?')}")
        return None
    pos = el.pos() + origem
    canvas.cena.addItem(el)
    el.setPos(pos)
    return el
