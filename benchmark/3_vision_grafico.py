"""
3_vision_grafico.py · Gráfico calidad frente a coste del benchmark de visión
============================================================================

Lee resultados/3_vision.csv (lo genera 3_vision.py) y dibuja dos gráficos:
  - nota del juez frente a VRAM (GB)
  - nota del juez frente a segundos por imagen
Arriba a la izquierda = bueno y barato. La franja gris marca los modelos que
quedan a <= margen_decision de la mejor nota ("a la altura del mejor").

Sale un HTML (resultados/3_vision.html) que se abre con el navegador; no
necesita instalar nada (ni matplotlib). Pasando el ratón por un punto se ven
sus datos, y debajo está la tabla con los números.

Uso:  python benchmark/3_vision_grafico.py
"""
import csv
import html

import comun

ANCHO, ALTO = 460, 340
M_IZQ, M_DER, M_ARR, M_ABA = 48, 24, 16, 44


def leer_filas():
    with open(comun.DIR_RESULTADOS / "3_vision.csv", encoding="utf-8-sig") as f:
        filas = list(csv.DictReader(f))
    for f in filas:
        for col in ["nota_juez", "vram_gb", "seg_por_imagen", "cobertura"]:
            f[col] = float(f[col]) if f.get(col) not in (None, "") else None
        lo, _, hi = (f.get("ic95_nota") or "").partition("-")
        f["ic"] = (float(lo), float(hi)) if hi else None
    return [f for f in filas if f["nota_juez"] is not None]


def escala(valor, minimo, maximo, desde, hasta):
    return desde + (valor - minimo) / ((maximo - minimo) or 1) * (hasta - desde)


def ticks(minimo, maximo, n=5):
    paso = (maximo - minimo) / (n - 1)
    return [minimo + i * paso for i in range(n)]


def panel(filas, campo_x, titulo_x, margen):
    puntos = [f for f in filas if f[campo_x] is not None]
    if not puntos:
        return f'<p class="vacio">Sin datos de {html.escape(titulo_x)}.</p>'
    x_max = max(f[campo_x] for f in puntos) * 1.15
    notas = [v for f in puntos for v in ((f["ic"] or (f["nota_juez"],) * 2) + (f["nota_juez"],))]
    y_min, y_max = max(1, min(notas) - 0.3), min(5, max(notas) + 0.2)
    px = lambda v: escala(v, 0, x_max, M_IZQ, ANCHO - M_DER)
    py = lambda v: escala(v, y_min, y_max, ALTO - M_ABA, M_ARR)

    partes = [f'<svg viewBox="0 0 {ANCHO} {ALTO}" role="img" aria-label="Nota del juez frente a {html.escape(titulo_x)}">']
    # Franja "a la altura del mejor"
    mejor = max(f["nota_juez"] for f in puntos)
    y_franja = py(min(mejor, y_max))
    partes.append(f'<rect class="franja" x="{M_IZQ}" y="{y_franja:.1f}" width="{ANCHO - M_IZQ - M_DER}" '
                  f'height="{py(max(mejor - margen, y_min)) - y_franja:.1f}"/>')
    partes.append(f'<text class="eje" x="{M_IZQ + 6}" y="{y_franja + 12:.1f}">a ≤ {margen} del mejor</text>')
    # Rejilla y ejes
    for v in ticks(y_min, y_max):
        partes.append(f'<line class="rejilla" x1="{M_IZQ}" x2="{ANCHO - M_DER}" y1="{py(v):.1f}" y2="{py(v):.1f}"/>')
        partes.append(f'<text class="eje" x="{M_IZQ - 6}" y="{py(v) + 4:.1f}" text-anchor="end">{v:.1f}</text>')
    for v in ticks(0, x_max):
        partes.append(f'<text class="eje" x="{px(v):.1f}" y="{ALTO - M_ABA + 16}" text-anchor="middle">{v:.0f}</text>')
    partes.append(f'<line class="base" x1="{M_IZQ}" x2="{ANCHO - M_DER}" y1="{ALTO - M_ABA}" y2="{ALTO - M_ABA}"/>')
    partes.append(f'<text class="eje" x="{(M_IZQ + ANCHO - M_DER) / 2}" y="{ALTO - 6}" text-anchor="middle">'
                  f'{html.escape(titulo_x)} (menos = más barato)</text>')
    partes.append(f'<text class="eje" transform="translate(12 {(M_ARR + ALTO - M_ABA) / 2}) rotate(-90)" '
                  f'text-anchor="middle">Nota del juez (1–5)</text>')
    ocupadas = []                       # cajas de etiquetas ya puestas, para que no se pisen
    # Puntos: pequeños = círculo azul, grandes = cuadrado naranja; IC95 como bigote
    for f in puntos:
        x, y = px(f[campo_x]), py(f["nota_juez"])
        grupo = "grande" if f["grupo"] == "grande" else "pequeno"
        datos = (f'{f["modelo"]} · {f["grupo"]}&#10;nota {f["nota_juez"]:.2f} (IC95 {f.get("ic95_nota", "")})'
                 f'&#10;VRAM {f["vram_gb"]} GB · {f["seg_por_imagen"]} s/imagen&#10;cobertura {f["cobertura"]}'
                 f'&#10;{f.get("decision", "")}')
        partes.append(f'<g class="punto {grupo}" tabindex="0" data-info="{html.escape(datos)}">')
        if f["ic"]:
            partes.append(f'<line class="bigote" x1="{x:.1f}" x2="{x:.1f}" y1="{py(f["ic"][0]):.1f}" y2="{py(f["ic"][1]):.1f}"/>')
        if f.get("decision") == "ELEGIDO":
            partes.append(f'<circle class="anillo" cx="{x:.1f}" cy="{y:.1f}" r="10"/>')
        if grupo == "grande":
            partes.append(f'<rect class="marca" x="{x - 5:.1f}" y="{y - 5:.1f}" width="10" height="10" rx="2"/>')
        else:
            partes.append(f'<circle class="marca" cx="{x:.1f}" cy="{y:.1f}" r="5.5"/>')
        partes.append(f'<circle class="diana" cx="{x:.1f}" cy="{y:.1f}" r="14"/>')
        etiqueta = f["modelo"] + (" ★ elegido" if f.get("decision") == "ELEGIDO" else "")
        anclaje = "end" if x > ANCHO * 0.7 else "start"
        dx = -12 if anclaje == "end" else 12
        ancho_txt = len(etiqueta) * 6.2
        x0 = x + dx - (ancho_txt if anclaje == "end" else 0)
        y_txt = y - 8
        while any(abs(y_txt - oy) < 13 and x0 < ox1 and x0 + ancho_txt > ox0 for ox0, ox1, oy in ocupadas):
            y_txt += 13
        ocupadas.append((x0, x0 + ancho_txt, y_txt))
        partes.append(f'<text class="etiqueta" x="{x + dx:.1f}" y="{y_txt:.1f}" text-anchor="{anclaje}">'
                      f'{html.escape(etiqueta)}</text></g>')
    partes.append("</svg>")
    return "".join(partes)


def tabla(filas):
    columnas = ["modelo", "grupo", "casos_ok", "nota_juez", "ic95_nota", "fidelidad", "completitud",
                "relaciones", "espanol", "cobertura", "seg_por_imagen", "vram_gb", "decision"]
    cab = "".join(f"<th>{c}</th>" for c in columnas)
    cuerpo = "".join("<tr>" + "".join(f"<td>{html.escape(comun._txt(f.get(c)))}</td>" for c in columnas) + "</tr>"
                     for f in filas)
    return f"<table><thead><tr>{cab}</tr></thead><tbody>{cuerpo}</tbody></table>"


ESTILO = """
:root { --fondo:#f9f9f9; --superficie:#ffffff; --tinta:#191919; --tinta2:#666666; --rejilla:#e7e7e7;
        --base:#c2c2c2; --pequeno:#257de0; --grande:#f47230; --franja:rgba(11,11,11,0.05); }
@media (prefers-color-scheme: dark) {
  :root { --fondo:#0b0b0b; --superficie:#191919; --tinta:#efefef; --tinta2:#9c9c9c; --rejilla:#303030;
          --base:#474747; --pequeno:#338ced; --grande:#e76624; --franja:rgba(255,255,255,0.06); } }
body { font-family: system-ui, sans-serif; background:var(--fondo); color:var(--tinta); margin:24px; }
h1 { font-size:20px; margin:0 0 4px; } p.sub { color:var(--tinta2); margin:0 0 16px; font-size:14px; }
.paneles { display:flex; flex-wrap:wrap; gap:16px; }
.tarjeta { background:var(--superficie); border:1px solid var(--rejilla); border-radius:8px; padding:12px; flex:1 1 420px; }
.tarjeta h2 { font-size:14px; margin:0 0 8px; color:var(--tinta2); font-weight:600; }
svg { width:100%; height:auto; overflow:visible; }
.rejilla { stroke:var(--rejilla); stroke-width:1; } .base { stroke:var(--base); stroke-width:1; }
.eje { fill:var(--tinta2); font-size:11px; } .etiqueta { fill:var(--tinta); font-size:11px; }
.franja { fill:var(--franja); }
.pequeno .marca { fill:var(--pequeno); } .grande .marca { fill:var(--grande); }
.marca { stroke:var(--superficie); stroke-width:2; }
.bigote { stroke:var(--tinta2); stroke-width:1.5; }
.anillo { fill:none; stroke:var(--tinta); stroke-width:1.5; }
.diana { fill:transparent; cursor:pointer; }
.punto:focus { outline:none; } .punto:focus .marca, .punto:hover .marca { stroke:var(--tinta); }
.leyenda { display:flex; gap:16px; font-size:13px; color:var(--tinta2); margin:8px 0 16px; }
.leyenda span::before { content:""; display:inline-block; width:10px; height:10px; margin-right:6px; vertical-align:-1px; }
.leyenda .lp::before { background:var(--pequeno); border-radius:50%; }
.leyenda .lg::before { background:var(--grande); border-radius:2px; }
#tip { position:fixed; pointer-events:none; background:var(--superficie); color:var(--tinta); border:1px solid var(--base);
       border-radius:6px; padding:6px 8px; font-size:12px; white-space:pre; display:none; box-shadow:0 2px 8px rgba(0,0,0,.15); }
table { border-collapse:collapse; margin-top:20px; font-size:12px; background:var(--superficie); }
th, td { border-bottom:1px solid var(--rejilla); padding:4px 8px; text-align:left; } th { color:var(--tinta2); }
"""

SCRIPT = """
const tip = document.getElementById('tip');
document.querySelectorAll('.punto').forEach(p => {
  const ver = e => { tip.textContent = p.dataset.info; tip.style.display = 'block';
    const r = e.clientX !== undefined ? e : p.getBoundingClientRect();
    tip.style.left = ((r.clientX ?? r.left) + 14) + 'px'; tip.style.top = ((r.clientY ?? r.top) + 14) + 'px'; };
  p.addEventListener('mousemove', ver); p.addEventListener('focus', ver);
  p.addEventListener('mouseleave', () => tip.style.display = 'none');
  p.addEventListener('blur', () => tip.style.display = 'none');
});
"""


def main():
    filas = leer_filas()
    margen = comun.leer_json(comun.RUTA_MODELOS)["jueces_vision"]["margen_decision"]
    pagina = f"""<!DOCTYPE html><html lang="es"><head><meta charset="utf-8">
<title>Benchmark de visión: calidad frente a coste</title><style>{ESTILO}</style></head><body>
<h1>Modelos de visión: calidad frente a coste</h1>
<p class="sub">Nota media de dos jueces (1–5) con su intervalo del 95 %. Arriba a la izquierda = bueno y barato.
La franja gris son los modelos a ≤ {margen} puntos del mejor; entre ellos se elige el que menos VRAM usa.</p>
<div class="leyenda"><span class="lp">pequeño (4–12B)</span><span class="lg">grande (27–31B)</span></div>
<div class="paneles">
<div class="tarjeta"><h2>Nota frente a VRAM</h2>{panel(filas, "vram_gb", "VRAM en GB", margen)}</div>
<div class="tarjeta"><h2>Nota frente a velocidad</h2>{panel(filas, "seg_por_imagen", "Segundos por imagen", margen)}</div>
</div>
{tabla(filas)}
<div id="tip"></div><script>{SCRIPT}</script></body></html>"""
    ruta = comun.DIR_RESULTADOS / "3_vision.html"
    ruta.write_text(pagina, encoding="utf-8")
    print(f"Guardado: {ruta.relative_to(comun.RAIZ)}")


if __name__ == "__main__":
    main()
