// Interações de Interface (UI) - Guia do Turista Inteligente

/**
 * Alterna a visibilidade dos detalhes do cartão (Accordion)
 * @param {string} id - Identificador do cartão de viagem
 * @param {Event} event - Evento de clique
 */
function alternarCard(id, event) {
  // Ignora se o clique veio de botões de ação ou links
  if (event && event.target && event.target.closest(".btn-actions, .btn, button, a, form, input")) {
    return;
  }

  const container = document.getElementById(`detalhes-${id}`);
  const indicador = document.getElementById(`indicador-${id}`);
  if (!container) return;

  const estaOculto = container.classList.contains("hidden");
  if (estaOculto) {
    container.classList.remove("hidden");
    if (indicador) {
      indicador.innerText = "▲";
      indicador.classList.add("ativo");
    }
  } else {
    container.classList.add("hidden");
    if (indicador) {
      indicador.innerText = "▼";
      indicador.classList.remove("ativo");
    }
  }
}

/**
 * Prevenção de múltiplos cliques, feedback visual e recuperação automática do botão
 */
let submetido = false;


function resetarEstadoBotao() {
  submetido = false;
  const btn = document.getElementById("btnGerarGuia");
  if (btn) {
    btn.disabled = false;
    btn.innerText = "Gerar Guia com APIs & IA (Python)";
    btn.style.opacity = "1";
    btn.style.cursor = "pointer";
  }
}

// Garante que o botão seja liberado em caso de restauração de cache (BFCache / Navegação)
window.addEventListener("pageshow", (event) => {
  if (event.persisted) resetarEstadoBotao();
});

document.addEventListener("DOMContentLoaded", function () {
  const form = document.getElementById("formCriarViagem");

  if (form) {
    const campos = form.elements;
    function atualizarVeiculo(redefinir) {
      const eletrico = campos.tipo_veiculo.value === "eletrico";
      document.getElementById("unidadeCapacidade").textContent = eletrico ? "Bateria (kWh)" : "Tanque (L)";
      document.getElementById("unidadeConsumo").textContent = eletrico ? "Eficiência (km/kWh)" : "Consumo (km/L)";
      if (redefinir) {
        campos.capacidade.value = eletrico ? 60 : 50;
        campos.consumo.value = eletrico ? 6 : 12;
      }
    }
    campos.tipo_veiculo.addEventListener("change", () => atualizarVeiculo(true));
    atualizarVeiculo(false);
    form.addEventListener("submit", function (e) {
      // Se os campos obrigatórios não foram preenchidos, não trava o botão
      if (!form.checkValidity()) {
        return;
      }

      if (submetido) {
        // Bloqueia cliques duplos rápidos
        e.preventDefault();
        return false;
      }

      submetido = true;
      const btn = document.getElementById("btnGerarGuia");
      if (btn) {
        btn.disabled = true;
        btn.innerText = "⏳ Consultando APIs e Gemini AI...";
        btn.style.opacity = "0.75";
        btn.style.cursor = "not-allowed";
      }
    });
  }
});
