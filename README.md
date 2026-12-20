# Guia do Turista Inteligente

Projeto acadêmico da [Atividade 2 de Automação Web com Python](https://maykolsampaio.github.io/cursos-maykol/cursos/automacao-web-python/unidade-1/atividade-2/). O viajante informa cidades brasileiras, UFs e veículo. O sistema reúne clima, percurso, estimativas de paradas e um guia de turismo e culinária. A [matriz de validação](docs/VALIDACAO_ATIVIDADE_2.md) relaciona os seis testes ao código e à demonstração.

## Instalação no PowerShell

Use Python 3.11 ou superior. Na raiz do repositório, execute em uma instalação nova

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
if (!(Test-Path .env)) { Copy-Item .env.example .env }
python -c "import secrets; print(secrets.token_hex(32))"
```

Salve a saída do último comando em `SECRET_KEY` no arquivo local `.env`. Mantenha esse valor privado e estável. Sem ele, cada inicialização gera uma chave aleatória e invalida as sessões antigas. Variáveis do ambiente têm precedência sobre o arquivo.

| Variável | Configuração |
|---|---|
| GOOGLE_CLIENT_ID | No Google Cloud, configure o consentimento e crie um cliente OAuth do tipo aplicação Web. Cadastre a origem JavaScript exata `http://127.0.0.1:8001` e copie o ID público. Se usar localhost, cadastre essa origem separadamente. |
| GEMINI_API_KEY | Crie uma chave no Google AI Studio. GOOGLE_API_KEY é alternativa. Sem ambas, o guia local funciona. |
| GEMINI_TIMEOUT | 30.0 segundos por padrão. |
| PORT | 8001. Atualize a origem Google se alterar a porta. |
| SESSION_COOKIE_SECURE | 0 para HTTP local. Use 1 em HTTPS. |
| FLASK_DEBUG | Desligado por padrão. Reserve 1 para desenvolvimento local. |

```powershell
python app.py
```

Abra [a página inicial](http://127.0.0.1:8001). O modo visitante funciona sem credenciais. A localização das cidades depende da rede. Se o Google indicar origin_mismatch, confira protocolo, host, porta e cliente configurado. O SDK entrega o JWT ao JavaScript, que envia o formulário local ao Flask. Não é necessário incluir segredo OAuth no navegador.

## Arquitetura e arquivos

O Flask atua como API Gateway. O navegador recebe HTML do Jinja e envia formulários ao servidor. Um cliente HTTPX por planejamento consulta os dois municípios, clima e rota. O backend calcula paradas, monta o contexto para o SDK google-genai, salva e redireciona para GET /.

| Caminho | Responsabilidade |
|---|---|
| app.py | Sessões, CSRF, rotas, concorrência e persistência |
| config.py, .env.example, requirements.txt | Configuração, modelo de ambiente e dependências |
| services.py | Google tokeninfo, Open-Meteo, OSRM e cálculos |
| planejamento.py | Prompt, modelos, formatação e guia de contingência |
| templates/index.html, static/css/style.css, static/js/app.js | Formulários, cartões, estilos e bloqueio de reenvio |
| static/data/estados_brasil.json | Catálogo público de UFs |
| instance/viagens.json | Base privada criada ao salvar o primeiro roteiro autenticado |
| tests/test_guia.py | Pytest, Flask Test Client, MockTransport e SDK simulado |
| APRESENTACAO_ATIVIDADE_2.md, docs/ | Demonstração e rastreabilidade |

## Rotas e segurança

| Método | URL | Função |
|---|---|---|
| GET | / | Login ou painel |
| POST | /auth/google/callback | Valida JWT pelo tokeninfo, audiência, emissor, expiração e identificador |
| POST | /auth/demo, /auth/logout | Iniciar visitante ou encerrar sessão |
| POST | /viagens/criar, /viagens/deletar/<id> | Criar ou excluir no escopo da conta ou sessão |
| GET | /viagens/json, /api/viagens/json, /api/viagens | Mesmo JSON filtrado. Sem sessão retorna 401 |

Os formulários enviam token CSRF da sessão e falhas retornam 403. A troca de identidade limpa a sessão. Cookies assinados usam HttpOnly e SameSite=Lax. As operações de entrada e saída usam POST para impedir mudanças de sessão por links externos. Erros 404 e 405 redirecionam para a página inicial.

## Paradas e contingência

O veículo parte a 100%. Multiplique capacidade por rendimento e por 0,85 para manter 15% de reserva.

| Veículo | Padrão | Alcance útil | Tempo por reposição estimado |
|---|---|---|---|
| Combustão | 50 L × 12 km/L | 510 km | 15 min |
| Elétrico | 60 kWh × 6 km/kWh | 306 km | 40 min |

O formulário e o servidor aceitam capacidade de 5 a 300 e rendimento de 1 a 50, com uma casa decimal. Para distância positiva, o número de reposições é `ceil(distância / alcance útil) - 1`. Em 1.020 km com o carro padrão, há uma parada no km 510. Cada reposição restaura 100%. Os primeiros 12 marcos são estimativas, sem localização de estabelecimentos. O total soma direção, reposições, 20 minutos de descanso a cada 150 minutos antes da chegada e refeições de 45 minutos em viagens acima de quatro horas, ao menos uma e depois conforme blocos de 270 minutos. As pausas são contabilizadas separadamente.

O Open-Meteo filtra resultados brasileiros e corrige a UF via admin1. O formulário exige localização válida e evita salvar uma capital no lugar de uma cidade inexistente. Clima indisponível aparece como N/D. Sem rota OSRM válida, o cartão sugere voos ou barcos e o tempo total fica nulo. Google e Open-Meteo usam 4 segundos e OSRM usa 6 segundos.

O Gemini recebe origem, destino, clima, percurso, veículo e cronograma. A ordem continua gemini-3.6-flash, gemini-3.5-flash e gemini-2.5-flash. O limite de espera de 30 segundos no ThreadPoolExecutor foi preservado porque o projeto registra gerações detalhadas de 13 a 26 segundos, acima dos 6 segundos sugeridos. O limite vale para a espera pelo conjunto de tentativas. Uma chamada já iniciada pode terminar em segundo plano. Falhas acionam o guia estruturado local.

## JSON e concorrência

A base saiu de `static/data/viagens.json` para impedir downloads públicos. Em outra instalação, com o servidor parado, preserve uma cópia privada da base anterior e mova-a para `instance/viagens.json` antes do primeiro uso, sem sobrescrever uma base existente. Não publique arquivos antigos nem o histórico que contenha dados pessoais.

A raiz contém versao_schema, atualizado_em, totais, provedores e usuarios. Cada identificador Google agrupa perfil, metadados e roteiros. Cada roteiro contém id, criado_em, origem, destino, geolocalizacao, telemetria (clima, percurso e gerenciador_paradas), dicas_destino e metadados com status_requisicao e status_servicos. A API usa a chave atual, reduz o perfil ao nome e recalcula totais dentro do escopo consultado. A exclusão do último roteiro mantém o perfil. Visitantes usam memória por sessão até sair ou reiniciar o processo.

O lock cobre leitura, alteração e substituição atômica pelo temporário no mesmo diretório. Em caso de base ilegível ou estrutura inválida detectada, o servidor responde 503. Preserve o original e restaure uma cópia válida antes de retomar. O threading.Lock protege threads de um processo. Execute apenas um processo para manter a consistência da base e da memória.

Durante o envio, o botão fica desabilitado sem temporizador. O backend aceita uma geração por usuário por vez, ignora repetições idênticas por dois segundos após sucesso e libera a reserva em finally. O redirecionamento 302 evita repetir o POST ao atualizar a página.

## Validação automatizada

```powershell
python -m pytest -v
python -m py_compile app.py config.py services.py planejamento.py tests/test_guia.py
python -m ruff check app.py config.py services.py planejamento.py tests
node --check static/js/app.js
```

Resultado local em Python 3.13.7 e Pytest 9.2.0 — **26 aprovados**. Os testes usam arquivos temporários e serviços simulados. Node é opcional para conferir o JavaScript. Caso o Windows bloqueie a pasta temporária do Pytest, execute antes da suíte

```powershell
New-Item -ItemType Directory -Force instance
$env:PYTEST_ADDOPTS="--basetemp=instance/test-$([guid]::NewGuid())"
```

Use sempre um caminho novo e exclusivo para o diretório temporário. Veja os procedimentos com serviços reais na matriz.
