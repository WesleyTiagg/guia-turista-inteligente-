# Validação da Atividade 2

[Enunciado oficial](https://maykolsampaio.github.io/cursos-maykol/cursos/automacao-web-python/unidade-1/atividade-2/) • [Demonstração](../APRESENTACAO_ATIVIDADE_2.md)

## Matriz de rastreabilidade

A suíte em tests/test_guia.py passou nos 26 casos com serviços simulados. A última coluna lista verificações manuais pendentes.

| Requisito | Arquivo | Função | Teste | Resultado automatizado | Pendente |
|---|---|---|---|---|---|
| 1. Google, visitante, logout e isolamento | services.py, app.py | verificar_token_google, google_callback, login_demo, logout, proteger_formularios | test_autenticacao, test_json | Aprovado | Consentimento e origem Google reais |
| 2. IA resiliente, veículo e reserva | planejamento.py, services.py, app.py | obter_guia_destino_com_diagnostico, calcular_gerenciador_paradas, validar_veiculo, criar_viagem | test_gemini, test_modelos, test_paradas, test_validacao | Aprovado | Guia real e apresentação dos cartões |
| 3. 404, 405 e PRG | app.py | pagina_nao_encontrada, metodo_nao_permitido, criar_viagem | test_prg | Aprovado | Recarregar no navegador |
| 4. Cliques e concorrência | static/js/app.js, app.py | submit, resetarEstadoBotao, criar_viagem, adicionar_viagem_usuario | test_duplicidade, test_liberacao, test_concorrencia | Backend aprovado e eventos JS simulados em Node | Spinner, voltar e duplo clique em navegador |
| 5. UF, clima e ilhas | services.py | buscar_coordenadas, obter_sigla_uf, obter_clima, obter_percurso | test_geografia, test_falhas | Aprovado | Consultar Open-Meteo e OSRM ao vivo |
| 6. JSON hierárquico privado e íntegro | app.py, config.py | ver_viagens_json, _carregar_dados_sem_lock, _salvar_dados_sem_lock, remover_viagem_usuario | test_json, test_concorrencia, test_base_invalida, test_escrita_atomica | Aprovado | Reiniciar servidor e conferir persistência com conta de teste |

## Demonstração manual com rede

1. Configure o ambiente conforme o README. Use uma conta de teste e uma janela privada para o visitante. Confira que sair do visitante descarta seus dados.
2. Inicie com GEMINI_API_KEY inválida e gere Teresina → Brasília. Confira guia alternativo e diagnóstico. Reinicie com chave válida e compare o roteiro. Troque de veículo, confira unidades, 510 e 306 km úteis e ajuste os valores.
3. Digite /inexistente e /viagens/criar na barra do navegador. Verifique retorno à página inicial e atualize após uma criação.
4. Clique duas vezes e aguarde mais de 12 segundos quando possível. Confira o bloqueio, um cartão novo e a navegação de volta. Verifique também o layout em tela estreita.
5. Informe Teresina/RJ e Fernando de Noronha/PE. Confira correção para PI e aviso de rota indisponível. Repita com cidade fictícia e confira a mensagem.
6. Abra Ver JSON (API) e confira os três endereços. Verifique o tipo application/json, a árvore, os totais e os status. Reinicie, entre de novo com a mesma conta e exclua um roteiro de teste. Confirme isolamento com outra conta.

## Decisões em relação ao exemplo do professor

- POST com CSRF para entrada de visitante e saída. O exemplo usa GET.
- Base privada em instance e projeção filtrada na API para preservar dados pessoais.
- O arredondamento para cima seguido de subtração evita contar a chegada como reposição em múltiplos exatos da autonomia.
- Limite Gemini preservado em 30 segundos por solicitação do projeto. A justificativa e as estimativas de duração estão no README.
