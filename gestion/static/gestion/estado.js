// Filtra la lista al tocar la barra o al escribir, sin recargar la página.
const filas = [...document.querySelectorAll("#estado-clientes tbody tr")];
const enlaces = [...document.querySelectorAll("[data-ver]")];
const buscar = document.getElementById("buscar");
const conteo = document.getElementById("conteo");
// Permite buscar "jose" y encontrar "José".
const simple = (texto) => texto.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const nombres = filas.map((fila) => simple(fila.cells[0].textContent));

function filtrar() {
  const ver = new URLSearchParams(location.search).get("ver") ?? "";
  const activo = enlaces.some((enlace) => enlace.dataset.ver === ver) ? ver : "";
  const texto = simple(buscar.value.trim());
  let visibles = 0;
  filas.forEach((fila, i) => {
    const grupo = fila.dataset.grupo;
    const coincide = !activo || grupo === activo || grupo.startsWith(activo + "-");
    fila.hidden = !coincide || !nombres[i].includes(texto);
    visibles += !fila.hidden;
  });
  for (const enlace of enlaces) {
    if (enlace.dataset.ver === activo) enlace.setAttribute("aria-current", "true");
    else enlace.removeAttribute("aria-current");
  }
  document.querySelector(".tramos").classList.toggle("filtrada", activo !== "");
  conteo.textContent = `${visibles} de ${filas.length} clientes`;
}

for (const enlace of enlaces) {
  enlace.addEventListener("click", (evento) => {
    if (evento.ctrlKey || evento.metaKey || evento.shiftKey) return;
    evento.preventDefault();
    // Tocar de nuevo el tramo elegido quita el filtro.
    const quitar = enlace.getAttribute("aria-current") === "true";
    history.pushState(null, "", quitar ? location.pathname : enlace.href);
    filtrar();
  });
}
buscar.addEventListener("input", filtrar);
addEventListener("popstate", filtrar);
filtrar();
