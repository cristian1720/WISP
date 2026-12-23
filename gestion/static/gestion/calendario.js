// Calendario de meses de Registrar pago y de Soportes.
const { porRevisar, ultimoMes, soloMarcados, valorFijo, meses } = JSON.parse(
  document.getElementById("calendario").textContent
);
const casillas = [...document.querySelectorAll("[name=mes]")];
const valor = document.querySelector("[name=valor]");
const cubre = document.getElementById("cubre");
const atajos = document.getElementById("atajos");
const anio = document.getElementById("anio");
const pesos = (n) => "$ " + n.toLocaleString("es-CO", { useGrouping: "always" });
const deudas = meses.filter((m) => m.tipo === "debe");
const adelantos = meses.filter((m) => m.tipo === "adelanto");
const marcados = () => {
  const claves = new Set(casillas.filter((c) => c.checked).map((c) => c.value));
  return meses.filter((m) => claves.has(m.clave));
};

function linea(texto) {
  const fila = document.createElement("li");
  fila.textContent = texto;
  cubre.append(fila);
}
// Mismo orden que al guardar: los marcados, lo que debe y los próximos meses.
function mostrar() {
  const elegidos = marcados();
  const resto = soloMarcados ? [] : [...deudas, ...adelantos].filter((m) => !elegidos.includes(m));
  let queda = Number(valor.value) || 0;
  cubre.replaceChildren();
  for (const m of [...elegidos, ...resto]) {
    if (queda <= 0) {
      if (valor.value && elegidos.includes(m)) linea(`${m.mes}: no alcanza`);
      continue;
    }
    const abono = Math.min(queda, m.valor);
    queda -= abono;
    const falta = m.valor - abono;
    linea(m.mes + (m.tipo === "adelanto" ? ", adelantado" : "") + ": " + pesos(abono) + (falta ? ` (faltarían ${pesos(falta)})` : ""));
  }
  if (queda > 0) linea(`Sobran ${pesos(queda)}${soloMarcados ? ". Marca más meses o revisa el valor." : " que no se pueden aplicar. Revisa el valor."}`);
  if (!cubre.children.length) linea("Marca los meses o escribe el valor recibido.");
  const claves = elegidos.map((m) => m.clave).join();
  for (const b of atajos?.children ?? []) b.setAttribute("aria-pressed", b.dataset.claves === claves);
}
function sumar() {
  // En un soporte el valor es el que dice la foto.
  if (!valorFijo) valor.value = marcados().reduce((total, m) => total + m.valor, 0) || "";
  mostrar();
}
function verAnio() {
  for (const f of document.querySelectorAll("[data-anio]")) f.hidden = f.dataset.anio !== anio.value;
}
if (anio) {
  const opciones = deudas.length ? [["Solo lo que debe", deudas]] : [];
  const delAnio = meses.filter((m) => m.clave.slice(0, 4) === ultimoMes.slice(0, 4) && m.clave <= ultimoMes);
  if (delAnio.some((m) => m.tipo === "revisar")) {
    opciones.push([`Todo ${ultimoMes.slice(0, 4)} hasta ${delAnio.at(-1).mes.split(" ")[0]}`, delAnio]);
  }
  for (const n of porRevisar ? [] : [1, 2, 3, 6, 12]) {
    if (n <= adelantos.length) opciones.push([(deudas.length ? "+ " : "Próximos ") + n + (n > 1 ? " meses" : " mes"), [...deudas, ...adelantos.slice(0, n)]]);
  }
  for (const [texto, lista] of opciones) {
    const claves = lista.map((m) => m.clave).sort();
    const b = document.createElement("button");
    b.type = "button"; b.textContent = texto.replace("Próximos 1", "Próximo"); b.dataset.claves = claves.join();
    b.addEventListener("click", () => {
      for (const c of casillas) c.checked = claves.includes(c.value);
      anio.value = claves[0].slice(0, 4);
      verAnio();
      sumar();
    });
    atajos.append(b);
  }
  anio.addEventListener("change", verAnio);
  for (const c of casillas) c.addEventListener("change", sumar);
  verAnio();
}
valor.addEventListener("input", mostrar);
mostrar();
