"""Aplicação Flask Principal - Guia do Turista Inteligente (API Gateway em Python)."""

import json
import os
import re
import secrets
import threading
import time
import uuid
from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

import httpx
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from config import (
    ESTADOS_BRASIL,
    GOOGLE_CLIENT_ID,
    PORT,
    VIAGENS_FILE,
)
from planejamento import obter_guia_destino_com_diagnostico
from services import (
    buscar_coordenadas,
    calcular_gerenciador_paradas,
    extrair_distancia_e_tempo,
    obter_clima,
    obter_percurso,
    validar_veiculo,
    verificar_token_google,
)

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.getenv("SECRET_KEY") or secrets.token_hex(32),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE") == "1",
    MAX_CONTENT_LENGTH=64 * 1024,
)


@app.before_request
def proteger_formularios():
    # Não servir bases antigas ou temporários mesmo se forem restaurados em static/.
    if request.endpoint == "static" and (request.view_args or {}).get("filename") not in {
        "css/style.css", "js/app.js", "data/estados_brasil.json"
    }:
        return redirect(url_for("index"))
    if request.method == "POST" and request.endpoint:
        token = session.get("csrf")
        recebido = request.form.get("csrf", "")
        if not token or not recebido.isascii() or not secrets.compare_digest(token, recebido):
            return "Formulário expirado. Reabra a página inicial.", 403


@app.after_request
def proteger_cache(resposta):
    if request.endpoint != "static":
        resposta.headers["Cache-Control"] = "private, no-store"
    return resposta


def agora_iso() -> str:
    return datetime.now(UTC).isoformat()

# Controle de concorrência para leitura e escrita segura no arquivo JSON
lock_arquivo_json = threading.Lock()

# Armazenamento volátil de roteiros em memória para sessões de visitantes
viagens_visitante_memoria: dict[str, list[dict[str, Any]]] = {}

# Controle de concorrência e idempotência contra cliques duplicados
requisicoes_ativas: set[str] = set()
requisicoes_recentes: dict[tuple, float] = {}
lock_requisicoes = threading.Lock()


# ==============================================================================
# 👤 RESPONSABILIDADE DO ALUNO 4: Persistência JSON, Sanitização e Manipulação
# ==============================================================================


def sanitizar_entrada(texto: str, max_len: int = 80) -> str:
    """Higieniza entradas de texto removendo tags HTML, caracteres de controle e espaços extras."""
    texto = re.sub(r"<[^>]*>", "", str(texto))
    texto = re.sub(r"[\x00-\x1f\x7f]", "", texto)
    return re.sub(r"\s+", " ", texto).strip()[:max_len]


def criar_estrutura_padrao_viagens() -> dict[str, Any]:
    """Retorna a estrutura inicial do payload JSON de viagens com metadados e provedores."""
    return {
        "versao_schema": "1.0",
        "descricao": "Base consolidada de roteiros turísticos e telemetria por usuário",
        "atualizado_em": agora_iso(),
        "total_usuarios": 0,
        "total_roteiros": 0,
        "provedores": {
            "geocoding": "Open-Meteo Geocoding API",
            "previsao_tempo": "Open-Meteo Forecast API",
            "roteamento": "OSRM Routing Engine",
            "inteligencia_artificial": "Google Gemini (gemini-3.6-flash)",
        },
        "usuarios": {},
    }


def carregar_dados_viagens_json() -> dict[str, Any]:
    """Lê a base completa de viagens de instance/viagens.json de forma thread-safe com lock_arquivo_json."""
    with lock_arquivo_json:
        return _carregar_dados_sem_lock()


class ErroBase(Exception):
    pass


@app.errorhandler(ErroBase)
def base_indisponivel(erro):
    return jsonify(erro="Base indisponível. Verifique o arquivo de viagens."), 503


def _carregar_dados_sem_lock() -> dict[str, Any]:
    try:
        with VIAGENS_FILE.open(encoding="utf-8") as arquivo:
            dados = json.load(arquivo)
    except FileNotFoundError:
        return criar_estrutura_padrao_viagens()
    except (ValueError, OSError) as erro:
        raise ErroBase from erro
    if not isinstance(dados, dict) or dados.get("versao_schema") != "1.0" or not isinstance(dados.get("usuarios"), dict):
        raise ErroBase
    for usuario in dados["usuarios"].values():
        if not isinstance(usuario, dict) or not isinstance(usuario.get("roteiros"), list):
            raise ErroBase
        if not isinstance(usuario.get("metadados"), dict) or not isinstance(usuario.get("perfil"), dict):
            raise ErroBase
        for item in usuario["roteiros"]:
            if not isinstance(item, dict) or not isinstance(item.get("id"), str):
                raise ErroBase
    return dados


def salvar_dados_viagens_json(dados_completos: dict[str, Any]) -> None:
    with lock_arquivo_json:
        _carregar_dados_sem_lock()
        _salvar_dados_sem_lock(dados_completos)


def _salvar_dados_sem_lock(dados_completos: dict[str, Any]) -> None:
    usuarios = dados_completos["usuarios"]
    dados_completos.update(
        atualizado_em=agora_iso(),
        total_usuarios=len(usuarios),
        total_roteiros=sum(len(u["roteiros"]) for u in usuarios.values()),
    )
    temporario = VIAGENS_FILE.with_suffix(".tmp")
    try:
        VIAGENS_FILE.parent.mkdir(parents=True, exist_ok=True)
        with temporario.open("w", encoding="utf-8") as arquivo:
            json.dump(dados_completos, arquivo, ensure_ascii=False, indent=2, allow_nan=False)
        temporario.replace(VIAGENS_FILE)
    except OSError as erro:
        raise ErroBase from erro
    finally:
        temporario.unlink(missing_ok=True)


def obter_viagens_usuario(user_id: str) -> list[dict[str, Any]]:
    """Recupera a lista de roteiros: da memória para visitantes ou do arquivo JSON para logados."""
    if user_id.startswith("demo:"):
        with lock_arquivo_json:
            return list(viagens_visitante_memoria.get(user_id, []))
    dados = carregar_dados_viagens_json()
    return list(dados.get("usuarios", {}).get(user_id, {}).get("roteiros", []))


def adicionar_viagem_usuario(
    user_id: str,
    item: dict[str, Any],
    perfil_usuario: dict[str, Any] | None = None,
) -> None:
    """Adiciona um novo roteiro: na memória para visitante ou grava no JSON para usuário logado."""
    if user_id.startswith("demo:"):
        with lock_arquivo_json:
            if user_id in viagens_visitante_memoria:
                viagens_visitante_memoria[user_id].insert(0, item)
        return
    with lock_arquivo_json:
        dados = _carregar_dados_sem_lock()
        usuarios = dados.setdefault("usuarios", {})
        agora = agora_iso()
        usuario = usuarios.setdefault(
            user_id,
            {"perfil": perfil_usuario or {}, "metadados": {"criado_em": agora}, "roteiros": []},
        )
        if perfil_usuario:
            usuario["perfil"] = perfil_usuario
        usuario.setdefault("roteiros", []).insert(0, item)
        usuario["metadados"]["total_roteiros"] = len(usuario["roteiros"])
        usuario["metadados"]["atualizado_em"] = agora
        _salvar_dados_sem_lock(dados)


def remover_viagem_usuario(user_id: str, viagem_id: str) -> None:
    """Remove um roteiro específico pelo ID."""
    with lock_arquivo_json:
        if user_id.startswith("demo:"):
            if user_id in viagens_visitante_memoria:
                viagens_visitante_memoria[user_id] = [
                    item for item in viagens_visitante_memoria[user_id] if item["id"] != viagem_id
                ]
            return
        dados = _carregar_dados_sem_lock()
        usuario = dados["usuarios"].get(user_id)
        if not usuario or not any(item["id"] == viagem_id for item in usuario["roteiros"]):
            return
        usuario["roteiros"] = [item for item in usuario["roteiros"] if item["id"] != viagem_id]
        usuario["metadados"].update(total_roteiros=len(usuario["roteiros"]), atualizado_em=agora_iso())
        _salvar_dados_sem_lock(dados)


# ==============================================================================
# 👤 RESPONSABILIDADE DO ALUNO 3: Backend Gateway, Sessões, Rotas & Idempotência
# ==============================================================================


@app.route("/", methods=["GET"])
def index():
    """Renderiza a página principal (SSR com Jinja2)."""
    usuario = session.get("usuario")
    session.setdefault("csrf", secrets.token_urlsafe(32))
    viagens = obter_viagens_usuario(usuario["id"]) if usuario else []
    return render_template(
        "index.html", usuario=usuario, viagens=viagens, ufs=sorted(ESTADOS_BRASIL), client_id=GOOGLE_CLIENT_ID
    )


@app.route("/auth/google/callback", methods=["POST"])
def google_callback():
    """Recebe a credencial JWT do Google e valida 100% no Python."""
    token = request.form.get("credential", "")
    if not token or len(token) > 5000 or token != sanitizar_entrada(token, 5000):
        return redirect(url_for("index"))
    with httpx.Client() as client:
        usuario = verificar_token_google(client, token)
    if usuario is None:
        return redirect(url_for("index"))
    encerrar_sessao()
    session["usuario"] = usuario
    return redirect(url_for("index"))


@app.route("/auth/demo", methods=["POST"])
def login_demo():
    """Modo Visitante para desenvolvimento e testes locais."""
    user_id = f"demo:{uuid.uuid4().hex}"
    encerrar_sessao()
    with lock_arquivo_json:
        viagens_visitante_memoria[user_id] = []
    session["usuario"] = {"id": user_id, "nome": "Viajante Convidado", "email": "Modo demonstração", "foto": ""}
    return redirect(url_for("index"))


@app.route("/auth/logout", methods=["POST"])
def logout():
    """Encerra a sessão e descarta a memória de visitante."""
    encerrar_sessao()
    return redirect(url_for("index"))


def encerrar_sessao():
    usuario = session.get("usuario")
    session.clear()
    if usuario and usuario.get("id", "").startswith("demo:"):
        with lock_arquivo_json:
            viagens_visitante_memoria.pop(usuario["id"], None)


@app.route("/viagens/criar", methods=["POST"])
def criar_viagem():
    """Processa o formulário de criação com deduplicação (locks) e orquestração de APIs."""
    usuario = session.get("usuario")
    if not usuario:
        return redirect(url_for("index"))
    chave = usuario["id"]
    origem = request.form.get("origem_cidade", "").strip()
    destino = request.form.get("destino_cidade", "").strip()
    uf_origem = request.form.get("origem_uf", "").upper()
    uf_destino = request.form.get("destino_uf", "").upper()
    tipo = request.form.get("tipo_veiculo", "combustivel")
    try:
        capacidade, consumo = validar_veiculo(tipo, request.form.get("capacidade"), request.form.get("consumo"))
        if uf_origem not in ESTADOS_BRASIL or uf_destino not in ESTADOS_BRASIL:
            raise ValueError
        for cidade in (origem, destino):
            if not re.fullmatch(r"[A-Za-zÀ-ÖØ-öø-ÿ][A-Za-zÀ-ÖØ-öø-ÿ '.’\-]{0,79}", cidade):
                raise ValueError
    except ValueError:
        flash("Confira as cidades, as UFs e os dados do veículo.", "error")
        return redirect(url_for("index"))

    pedido = (chave, origem, destino, uf_origem, uf_destino, tipo, capacidade, consumo)
    with lock_requisicoes:
        agora = time.monotonic()
        for anterior, fim in list(requisicoes_recentes.items()):
            if agora - fim >= 2:
                del requisicoes_recentes[anterior]
        if chave in requisicoes_ativas or pedido in requisicoes_recentes:
            return redirect(url_for("index"))
        requisicoes_ativas.add(chave)
    try:
        with httpx.Client() as client:
            lat_o, lon_o, uf_o_real = buscar_coordenadas(client, origem, uf_origem, usar_fallback_capital=False)
            lat_d, lon_d, uf_d_real = buscar_coordenadas(client, destino, uf_destino, usar_fallback_capital=False)
            if (lat_o, lon_o) == (0.0, 0.0) or (lat_d, lon_d) == (0.0, 0.0):
                local = "origem" if (lat_o, lon_o) == (0.0, 0.0) else "destino"
                flash(f"Não foi possível localizar a cidade de {local}. Confira o nome e a UF informados.", "error")
                return redirect(url_for("index"))
            clima = obter_clima(client, lat_d, lon_d)
            percurso = obter_percurso(client, lat_o, lon_o, lat_d, lon_d)
        destino_formatado = f"{destino} - {uf_d_real or uf_destino}"
        origem_formatada = f"{origem} - {uf_o_real or uf_origem}"
        numeros_percurso = extrair_distancia_e_tempo(percurso)
        paradas = calcular_gerenciador_paradas(
            *(numeros_percurso or (0.0, 0.0)), capacidade, consumo, tipo
        )
        contexto_ia = (
            f"Viagem saindo de {origem_formatada}; clima atual no destino: "
            f"{clima['temperatura']}, umidade {clima['umidade']}, vento {clima['vento']}; "
            f"percurso: {percurso['distancia']} em {percurso['tempo']}; "
            f"{paradas['capacidade_tanque_bateria']}, {paradas['consumo_medio']}, "
            f"autonomia útil {paradas['autonomia_util_segura']}. {paradas['resumo_cronograma']}"
        )
        guia, diagnostico_ia = obter_guia_destino_com_diagnostico(destino_formatado, contexto_ia)
        status_geocoding_origem = "sucesso" if (lat_o, lon_o) != (0.0, 0.0) else "fallback"
        status_geocoding_destino = "sucesso" if (lat_d, lon_d) != (0.0, 0.0) else "fallback"
        status_servicos = {
            "geocoding": "sucesso" if status_geocoding_origem == status_geocoding_destino == "sucesso" else "fallback",
            "geocoding_origem": {"status": status_geocoding_origem, "mensagem": "Coordenadas localizadas" if status_geocoding_origem == "sucesso" else "Coordenadas da capital utilizadas"},
            "geocoding_destino": {"status": status_geocoding_destino, "mensagem": "Coordenadas localizadas" if status_geocoding_destino == "sucesso" else "Coordenadas da capital utilizadas"},
            "clima": "sucesso" if all(valor != "N/D" for valor in clima.values()) else "fallback",
            "percurso": "sucesso" if percurso.get("modal") != "indisponível" else "fallback",
            "gerenciador_paradas": "sucesso" if numeros_percurso else "fallback",
            "inteligencia_artificial": diagnostico_ia,
        }
        status_requisicao = "sucesso" if all(
            status == "sucesso"
            for status in (
                status_geocoding_origem,
                status_geocoding_destino,
                status_servicos["clima"],
                status_servicos["percurso"],
                diagnostico_ia["status"],
            )
        ) else "parcial"
        criado_em = agora_iso()
        item = {
            "id": uuid.uuid4().hex, "criado_em": criado_em,
            "origem": origem_formatada, "destino": destino_formatado,
            "geolocalizacao": {"origem": {"cidade": origem, "uf": uf_o_real or uf_origem, "latitude": lat_o, "longitude": lon_o},
                               "destino": {"cidade": destino, "uf": uf_d_real or uf_destino, "latitude": lat_d, "longitude": lon_d}},
            "telemetria": {"clima": clima, "percurso": percurso, "gerenciador_paradas": paradas},
            "dicas_destino": guia,
            "metadados": {
                "criado_em": criado_em,
                "atualizado_em": criado_em,
                "status_requisicao": status_requisicao,
                "status_servicos": status_servicos,
            },
        }
        adicionar_viagem_usuario(chave, item, usuario)
        with lock_requisicoes:
            requisicoes_recentes[pedido] = time.monotonic()
    finally:
        with lock_requisicoes:
            requisicoes_ativas.discard(chave)
    return redirect(url_for("index"))


@app.route("/viagens/deletar/<string:viagem_id>", methods=["POST"])
def deletar_viagem(viagem_id: str):
    """Exclui um roteiro da lista do usuário."""
    usuario = session.get("usuario")
    if usuario:
        remover_viagem_usuario(usuario["id"], viagem_id)
    return redirect(url_for("index"))


# ==============================================================================
# 👤 RESPONSABILIDADE DO ALUNO 4: Endpoint REST e Error Handlers Globais
# ==============================================================================


@app.route("/viagens/json", methods=["GET"])
@app.route("/api/viagens/json", methods=["GET"])
@app.route("/api/viagens", methods=["GET"])
def ver_viagens_json():
    usuario = session.get("usuario")
    if not usuario:
        return jsonify(erro="Entre para consultar seus roteiros."), 401
    chave = usuario["id"]
    dados = criar_estrutura_padrao_viagens()
    meta = {}
    if chave.startswith("demo:"):
        roteiros = deepcopy(obter_viagens_usuario(chave))
    else:
        registro = carregar_dados_viagens_json()["usuarios"].get(chave, {})
        meta = registro.get("metadados", {})
        roteiros = registro.get("roteiros", [])
    # Diagnósticos antigos podem conter mensagens brutas do SDK.
    for item in roteiros:
        ia = item.get("metadados", {}).get("status_servicos", {}).get("inteligencia_artificial")
        if isinstance(ia, dict):
            ia.pop("mensagem", None)
    meta["total_roteiros"] = len(roteiros)
    if roteiros:
        meta.setdefault("criado_em", roteiros[-1].get("criado_em"))
        meta.setdefault("atualizado_em", roteiros[0].get("criado_em"))
    dados.update(total_usuarios=1, total_roteiros=len(roteiros), atualizado_em=meta.get("atualizado_em"))
    dados["usuarios"]["atual"] = {"perfil": {"nome": usuario["nome"]}, "metadados": meta, "roteiros": roteiros}
    return jsonify(dados)


@app.errorhandler(405)
def metodo_nao_permitido(error):
    """Fallback para acessos GET em rotas POST (ex: digitar /viagens/criar na barra de endereços)."""
    return redirect(url_for("index"))


@app.errorhandler(404)
def pagina_nao_encontrada(error):
    """Fallback para rotas inexistentes redirecionando suavemente para a página principal."""
    return redirect(url_for("index"))


if __name__ == "__main__":
    print(f"🌍 Servidor Flask Guia do Turista rodando em http://localhost:{PORT}")
    app.run(host="127.0.0.1", port=PORT, debug=os.getenv("FLASK_DEBUG") == "1")
