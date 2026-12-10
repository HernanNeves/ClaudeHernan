// Modo claro/escuro. Carregado no <head> para a página já abrir na cor certa.
// Sem escolha guardada, segue o celular; o botão da lua grava a escolha neste aparelho.
(function () {
  var CHAVE = "pcm-tema", raiz = document.documentElement;
  function escolhido() { try { return localStorage.getItem(CHAVE); } catch (e) { return null; } }
  function atual() { return escolhido() || (matchMedia("(prefers-color-scheme: dark)").matches ? "escuro" : "claro"); }
  function aplicar(t) {
    raiz.setAttribute("data-tema", t);
    var cor = document.querySelector('meta[name="theme-color"]'); if (cor) cor.content = t === "escuro" ? "#0a2321" : "#0f3d3a";
    var b = document.getElementById("temaBtn");
    if (b) { b.setAttribute("aria-pressed", t === "escuro"); b.setAttribute("aria-label", t === "escuro" ? "Usar modo claro" : "Usar modo escuro"); b.title = b.getAttribute("aria-label"); }
  }
  aplicar(atual());
  matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function () { if (!escolhido()) aplicar(atual()); });
  document.addEventListener("DOMContentLoaded", function () {
    aplicar(atual());
    var b = document.getElementById("temaBtn"); if (!b) return;
    b.addEventListener("click", function () {
      var t = raiz.getAttribute("data-tema") === "escuro" ? "claro" : "escuro";
      try { localStorage.setItem(CHAVE, t); } catch (e) {}
      aplicar(t);
    });
  });
})();
