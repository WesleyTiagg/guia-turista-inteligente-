import json
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import httpx
import pytest

import app as gateway
import planejamento
import services

FORM = {
    "origem_cidade": "Teresina",
    "origem_uf": "RJ",
    "destino_cidade": "Brasília",
    "destino_uf": "DF",
}
CRIAR = "/viagens/criar"
GOOGLE = "/auth/google/callback"
APIS = ["/viagens/json", "/api/viagens/json", "/api/viagens"]


def responder(req):
    host = req.url.host
    if host == "oauth2.googleapis.com":
        token = req.url.params["id_token"]
        return {
            "aud": "teste" if token != "ruim" else "outro",
            "sub": "12" if token == "a" else "34",
            "exp": "4102444800",
            "iss": "accounts.google.com",
            "name": token,
            "email": "privado@example.org",
        }
    if host == "geocoding-api.open-meteo.com":
        nome = req.url.params["name"]
        cidades = {
            "Teresina": ("Piauí", -5),
            "Brasília": ("Distrito Federal", -15),
            "Fernando de Noronha": ("Pernambuco", -3),
        }
        if nome not in cidades:
            return {
                "results": [
                    {
                        "country_code": "US",
                        "name": nome,
                        "latitude": 30,
                        "longitude": -80,
                    }
                ]
            }
        estado, lat = cidades[nome]
        return {
            "results": [
                {
                    "country_code": "BR",
                    "name": nome,
                    "admin1": estado,
                    "latitude": lat,
                    "longitude": -42,
                }
            ]
        }
    if host == "api.open-meteo.com":
        return {
            "current": {
                "temperature_2m": 29,
                "relative_humidity_2m": 70,
                "wind_speed_10m": 10,
            }
        }
    assert host == "router.project-osrm.org"
    if "-3.0" in req.url.path:
        return {"code": "NoRoute"}
    return {"routes": [{"duration": 36000, "distance": 1020000}]}


@pytest.fixture(autouse=True)
def isolado(monkeypatch, tmp_path):
    monkeypatch.setattr(gateway, "VIAGENS_FILE", tmp_path / "viagens.json")
    monkeypatch.setattr(services, "GOOGLE_CLIENT_ID", "teste")
    monkeypatch.setattr(gateway, "GOOGLE_CLIENT_ID", "teste")
    monkeypatch.setattr(planejamento, "GEMINI_KEY", "")
    monkeypatch.setattr(planejamento.genai, "Client", Mock(side_effect=AssertionError))
    monkeypatch.setattr(gateway, "viagens_visitante_memoria", {})
    monkeypatch.setattr(gateway, "requisicoes_recentes", {})
    monkeypatch.setitem(gateway.app.config, "TESTING", True)
    cliente = httpx.Client
    transporte = httpx.MockTransport(
        lambda req: httpx.Response(200, json=responder(req))
    )
    monkeypatch.setattr(httpx, "Client", lambda: cliente(transport=transporte))


def post(c, url, **dados):
    with c.session_transaction() as sessao:
        dados["csrf"] = sessao["csrf"]
    return c.post(url, data=dados)


def entrar(token=None):
    c = gateway.app.test_client()
    assert b'name="csrf"' in c.get("/").data
    resposta = post(c, GOOGLE, credential=token) if token else post(c, "/auth/demo")
    assert resposta.status_code == 302
    assert b"formCriarViagem" in c.get("/").data
    return c


def roteiros(c):
    return c.get(APIS[0]).json["usuarios"]["atual"]["roteiros"]


def test_autenticacao():
    c = gateway.app.test_client()
    cookie = c.get("/").headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
    for url in [GOOGLE, "/auth/demo", "/auth/logout", CRIAR, "/viagens/deletar/abc"]:
        assert c.post(url).status_code == 403
    post(c, GOOGLE, credential="ruim")
    assert c.get(APIS[0]).status_code == 401
    a, b = entrar(), entrar()
    post(a, CRIAR, **FORM)
    assert len(roteiros(a)) == 1 and not roteiros(b)
    assert not gateway.VIAGENS_FILE.exists()
    post(a, "/auth/logout")
    assert a.get(APIS[0]).status_code == 401
    assert len(gateway.viagens_visitante_memoria) == 1


@pytest.mark.parametrize(
    "erro",
    [ValueError("chave inválida"), httpx.ConnectError("offline"), TimeoutError()],
)
def test_gemini(monkeypatch, erro):
    mock = Mock()
    mock.return_value.models.generate_content.side_effect = erro
    monkeypatch.setattr(planejamento.genai, "Client", mock)
    monkeypatch.setattr(planejamento, "GEMINI_KEY", "invalida")
    c = entrar()
    assert (
        post(
            c, CRIAR, **FORM, tipo_veiculo="eletrico", capacidade="70", consumo="5"
        ).status_code
        == 302
    )
    item = roteiros(c)[0]
    assert item["metadados"]["status_servicos"]["inteligencia_artificial"][
        "fallback_utilizado"
    ]
    assert "GUIA DE" in item["dicas_destino"]
    assert (
        "297.5 km"
        in mock.return_value.models.generate_content.call_args.kwargs["contents"]
    )
    assert "3 recarga(s)" in c.get("/").text


@pytest.mark.parametrize("tipo,util", [("combustivel", 510), ("eletrico", 306)])
def test_paradas(tipo, util):
    for km, n in [(10, 0), (util, 0), (2 * util, 1), (2 * util + 0.1, 2)]:
        gp = services.calcular_gerenciador_paradas(km, 600, tipo_veiculo=tipo)
        assert gp["autonomia_util_km"] == util
        assert (
            gp["paradas_abastecimento" if tipo == "combustivel" else "paradas_recarga"]
            == n
        )
        assert gp["paradas_descanso"] == 3 and gp["paradas_alimentacao"] == 2
        assert gp["tempo_total_min"] == 750 + n * (15 if tipo == "combustivel" else 40)
    assert (
        services.calcular_gerenciador_paradas(10, 15, tipo_veiculo=tipo)[
            "tempo_total_min"
        ]
        == 15
    )


@pytest.mark.parametrize(
    "campo,valor",
    [
        ("consumo", "NaN"),
        ("capacidade", "-1"),
        ("consumo", "inf"),
        ("origem_uf", "RJX"),
        ("tipo_veiculo", "aviao"),
        ("destino_cidade", "<b>"),
    ],
)
def test_validacao(campo, valor):
    c = entrar()
    post(c, CRIAR, **(FORM | {campo: valor}))
    assert not roteiros(c)


def test_prg():
    c = entrar()
    for resposta in [c.get("/inexistente"), c.get(CRIAR), post(c, CRIAR, **FORM)]:
        assert resposta.status_code == 302 and resposta.location == "/"
    assert c.get("/").status_code == c.get("/").status_code == 200
    assert len(roteiros(c)) == 1


def test_duplicidade(monkeypatch):
    a, b = entrar("a"), entrar("a")
    inicio, liberar = threading.Event(), threading.Event()
    original = gateway.obter_clima

    def lento(*args):
        inicio.set()
        assert liberar.wait(5)
        return original(*args)

    monkeypatch.setattr(gateway, "obter_clima", lento)
    with ThreadPoolExecutor() as pool:
        futuro = pool.submit(post, a, CRIAR, **FORM)
        assert inicio.wait(5)
        assert post(b, CRIAR, **FORM).status_code == 302
        liberar.set()
        assert futuro.result().status_code == 302
    post(b, CRIAR, **FORM)
    assert len(roteiros(a)) == 1


def test_liberacao(monkeypatch):
    c = entrar()
    with monkeypatch.context() as m:
        m.setattr(gateway, "obter_clima", Mock(side_effect=RuntimeError))
        with pytest.raises(RuntimeError):
            post(c, CRIAR, **FORM)
    post(c, CRIAR, **FORM)
    assert len(roteiros(c)) == 1


def test_concorrencia():
    def incluir(i):
        gateway.adicionar_viagem_usuario(str(i % 2), {"id": str(i)})
        dados = gateway.carregar_dados_viagens_json()
        assert dados["total_roteiros"] == sum(
            len(u["roteiros"]) for u in dados["usuarios"].values()
        )

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(incluir, range(30)))
    assert (
        json.loads(gateway.VIAGENS_FILE.read_text(encoding="utf8"))["total_roteiros"]
        == 30
    )


def test_geografia():
    c = entrar()
    post(c, CRIAR, **(FORM | {"destino_cidade": "Inexistente"}))
    assert not roteiros(c)
    post(
        c,
        CRIAR,
        **(FORM | {"destino_cidade": "Fernando de Noronha", "destino_uf": "PE"}),
    )
    item = roteiros(c)[0]
    assert item["origem"] == "Teresina - PI"
    assert item["telemetria"]["gerenciador_paradas"]["tempo_total_min"] is None
    assert "Sem rota direta" in c.get("/").text
    assert "Considere voos ou barcos" in c.get("/").text


@pytest.mark.parametrize("caso", ["http", "json", "rede"])
def test_falhas(caso):
    cliente = Mock()
    if caso == "rede":
        cliente.get.side_effect = httpx.ConnectError("offline")
    else:
        cliente.get.return_value = httpx.Response(
            500 if caso == "http" else 200,
            json=[],
            request=httpx.Request("GET", "https://teste"),
        )
    assert services.obter_clima(cliente, -5, -42)["vento"] == "N/D"
    assert services.obter_percurso(cliente, -5, -42, -6, -40)["modal"] == "indisponível"
    assert services.buscar_coordenadas(cliente, "Teresina", "PI", False) == (0, 0, "")
    assert services.verificar_token_google(cliente, "abc") is None


def test_json():
    a, b = entrar("a"), entrar("b")
    post(a, CRIAR, **FORM)
    item = roteiros(a)[0]
    post(b, "/viagens/deletar/" + item["id"])
    for url in APIS:
        assert gateway.app.test_client().get(url).status_code == 401
        assert b.get(url).json["total_roteiros"] == 0
        resp = a.get(url)
        assert resp.status_code == 200 and resp.mimetype == "application/json"
        assert resp.json["total_usuarios"] == resp.json["total_roteiros"] == 1
        assert "privado" not in resp.text and "email" not in resp.text
    assert a.get("/static/data/viagens.json").status_code == 302
    post(a, "/auth/logout")
    a = entrar("a")
    assert roteiros(a)[0] == item
    post(a, "/viagens/deletar/" + item["id"])
    dados = gateway.carregar_dados_viagens_json()
    assert (
        dados["total_roteiros"]
        == dados["usuarios"]["12"]["metadados"]["total_roteiros"]
        == 0
    )
    assert dados["total_usuarios"] == 1


@pytest.mark.parametrize("conteudo", ["{", "[]", '{"usuarios":{"a":null}}'])
def test_base_invalida(conteudo):
    gateway.VIAGENS_FILE.write_text(conteudo)
    with pytest.raises(gateway.ErroBase):
        gateway.adicionar_viagem_usuario("a", {"id": "1"})
    assert gateway.VIAGENS_FILE.read_text() == conteudo


def test_modelos(monkeypatch):
    cliente = Mock()
    gerar = cliente.return_value.models.generate_content
    gerar.side_effect = [Mock(text=""), Mock(text="**Guia**")]
    monkeypatch.setattr(planejamento.genai, "Client", cliente)
    monkeypatch.setattr(planejamento, "GEMINI_KEY", "teste")
    guia, status = planejamento.obter_guia_destino_com_diagnostico("Brasília")
    assert guia == "Guia" and status["modelo"] == planejamento.MODELOS_GEMINI[1]
    assert not status["fallback_utilizado"]


def test_escrita_atomica(monkeypatch):
    gateway.adicionar_viagem_usuario("1", {"id": "a"})
    antes = gateway.VIAGENS_FILE.read_bytes()
    with monkeypatch.context() as m:
        m.setattr(type(gateway.VIAGENS_FILE), "replace", Mock(side_effect=OSError))
        with pytest.raises(gateway.ErroBase):
            gateway.adicionar_viagem_usuario("1", {"id": "b"})
    assert gateway.VIAGENS_FILE.read_bytes() == antes
    assert not gateway.VIAGENS_FILE.with_suffix(".tmp").exists()
    assert len(gateway.obter_viagens_usuario("1")) == 1
