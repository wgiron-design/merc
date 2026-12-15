import io
import os
from datetime import datetime
import pymupdf

OUTPUT_PDF = r"c:\IA\MERC\MANUAL_OPERATIVO_RADAR_MERC_V1.pdf"

CSS = r"""
* {
  box-sizing: border-box;
}
body {
  font-family: Helvetica, Arial, sans-serif;
  font-size: 9pt;
  line-height: 1.4;
  color: #0f172a;
}
code {
  font-family: "Courier New", Courier, monospace;
  font-size: 7.8pt;
  background-color: #f1f5f9;
  color: #0369a1;
  padding: 1px 2px;
}
td code {
  font-size: 7.2pt;
}
.codeblock {
  font-family: "Courier New", Courier, monospace;
  font-size: 7.5pt;
  line-height: 1.35;
  background-color: #0f172a;
  color: #e2e8f0;
  padding: 8px 10px;
  border-left: 4px solid #0ea5e9;
  margin: 5px 0 9px 0;
  white-space: pre-wrap;
}
.cover {
  background-color: #0b192c;
  color: #f8fafc;
  padding: 15px 18px;
  border-top: 6px solid #0ea5e9;
  margin-bottom: 10px;
}
.cover-tag {
  display: inline-block;
  background-color: #0ea5e9;
  color: #082f49;
  font-weight: bold;
  font-size: 7.8pt;
  padding: 2px 7px;
  margin-bottom: 5px;
}
.cover h1 {
  margin: 4px 0 5px 0;
  font-size: 16.5pt;
  color: #ffffff;
  line-height: 1.2;
}
.cover p {
  margin: 0;
  font-size: 8.8pt;
  color: #cbd5e1;
}
.meta-strip {
  background-color: #f0f9ff;
  border: 1px solid #bae6fd;
  padding: 7px 10px;
  font-size: 7.9pt;
  color: #0c4a6e;
  margin-bottom: 10px;
}
h2 {
  font-size: 11.8pt;
  color: #0c4a6e;
  border-bottom: 2px solid #0ea5e9;
  padding-bottom: 3px;
  margin: 8px 0 6px 0;
}
h3 {
  font-size: 9.8pt;
  color: #1e293b;
  margin: 8px 0 4px 0;
}
p {
  margin: 0 0 5px 0;
}
ul, ol {
  margin: 3px 0 7px 0;
  padding-left: 16px;
}
li {
  margin-bottom: 3px;
}
table {
  width: 100%;
  border-spacing: 0;
  margin: 4px 0 9px 0;
  font-size: 8pt;
}
td {
  padding: 3.6px 5.5px;
  border: 1px solid #cbd5e1;
  vertical-align: top;
}
td.th-cell {
  background-color: #0f172a;
  color: #f8fafc;
  font-weight: bold;
  border: 1px solid #334155;
  padding: 4.5px 5.5px;
}
.card {
  border: 1px solid #cbd5e1;
  border-left: 4px solid #0ea5e9;
  background-color: #f8fafc;
  padding: 7px 10px;
  margin: 6px 0 8px 0;
}
.card-warn {
  border: 1px solid #fcd34d;
  border-left: 4px solid #d97706;
  background-color: #fffbeb;
  padding: 7px 10px;
  margin: 6px 0 8px 0;
}
.card-sec {
  border: 1px solid #fda4af;
  border-left: 4px solid #e11d48;
  background-color: #fff1f2;
  padding: 7px 10px;
  margin: 6px 0 8px 0;
}
.formula {
  background-color: #eff6ff;
  border: 1px solid #93c5fd;
  padding: 7px 10px;
  margin: 5px 0 8px 0;
  font-family: "Courier New", Courier, monospace;
  font-size: 7.9pt;
  color: #1e3a8a;
}
.badge-demo {
  background-color: #fef3c7;
  color: #92400e;
  border: 1px solid #f59e0b;
  padding: 0 3px;
  font-size: 7.4pt;
  font-weight: bold;
}
.badge-rsh {
  background-color: #d1fae5;
  color: #065f46;
  border: 1px solid #10b981;
  padding: 0 3px;
  font-size: 7.4pt;
  font-weight: bold;
}
"""

SEC_1 = r"""<!DOCTYPE html>
<html lang="es"><body>
<div class="cover">
  <div class="cover-tag">PLATAFORMA MERC V1.1 · CORTE VERTICAL 1</div>
  <h1>Manual Técnico-Operativo de la Fase 1: RADAR (T-1)</h1>
  <p>Guía de interpretación del Dashboard, fórmulas exactas de cálculo en PostGIS/Python, lectura de capas del Mapa SIG, dibujo en tiempo real e integración de servicios WFS externos.</p>
</div>

<div class="meta-strip">
  <b>Entorno activo:</b> <code>http://127.0.0.1:8000/</code> &nbsp;|&nbsp;
  <b>Motor SIG:</b> PostgreSQL 18 + PostGIS + pgRouting + H3 (<code>localhost:5433/merc</code>, CRS nativo <code>EPSG:32616</code> UTM Zona 16N) &nbsp;|&nbsp;
  <b>Padrón:</b> <code>RSH-MIDES-2026-Q4</code> (<code>29,877</code> hogares · <code>141,753</code> personas · <code>340</code> municipios) &nbsp;|&nbsp;
  <b>Generado:</b> __FECHA__
</div>

<h2>1. Regla de Oro y Arquitectura de Datos en RADAR</h2>
<p>Todo número y geometría que ves en la Fase 1 RADAR obedece tres reglas estructurales implementadas en el motor espacial (<code>cross_engine.py</code> y <code>radar.py</code>):</p>
<ul>
  <li><b>Regla Dual de Tablas (Cero inflación de puntos):</b> Todo cruce espacial SIG (<code>ST_Intersects</code> / <code>ST_DWithin</code>) se ejecuta únicamente sobre los <code>29,877</code> puntos de hogar en <code>public.rsh_hogares</code> (1 punto = 1 <code>hogar_id</code>). Todo conteo o desglose de población humana se calcula haciendo <code>JOIN public.rsh_personas USING (hogar_id)</code> sobre los <code>141,753</code> integrantes reales.</li>
  <li><b>Deduplicación por Hogar Único:</b> Si un hogar cae simultáneamente dentro de una zona de inundación y una de deslizamiento (o dentro de múltiples polígonos vecinos), primero se deduplica por <code>hogar_id</code> y luego se cuentan sus integrantes; por eso ningún hogar se cuenta dos veces en los totales generales.</li>
  <li><b>Llave Compuesta Comunitaria:</b> Los lugares poblados siempre se agrupan por <code>(cod_mun, ig6_cod_poblado, ig6_lugar_poblado)</code> y nunca solo por nombre, evitando fusionar comunidades homónimas (ejemplo verificado en La Unión <code>1909</code>: <i>EL ORATORIO</i> código <code>1909030</code> vs. <i>EL ORATORIO</i> código <code>1909039</code>).</li>
</ul>

<div class="card">
  <b>Distinción de Datos Oficiales vs. Demostrativos:</b> Los campos identificados como <span class="badge-rsh">RSH</span> provienen del padrón censal/RSH (pobreza PMT/NBI/IPM, menores, bono social, integrantes). Los campos marcados como <span class="badge-demo">[Dato Demo]</span> (índice físico de vivienda RAI, parcelas de cultivos, jefatura femenina, discapacidad, ingresos demo) son semillas deterministas para demostración técnica hasta la ingesta de las bases institucionales sectoriales (UDEVIPO/MAGA).
</div>

<div class="card">
  <b>Contenido de este manual:</b><br/>
  <b>Sección 2:</b> Barra Superior (Shell), Cinta RADAR, Buffer y Roles RBAC/PII.<br/>
  <b>Sección 3:</b> Fórmulas exactas del Dashboard (Motor LPA-V, 6 KPIs, Paneles 1-3, Tabla y Exportadores).<br/>
  <b>Sección 4:</b> Cómo interpretar las 10 capas del Mapa SIG 2D/3D.<br/>
  <b>Sección 5:</b> Cómo dibujar áreas en tiempo real (4 modos SIG + validación + gobernanza).<br/>
  <b>Sección 6:</b> Cómo conectar un servicio WFS externo (3 vías operativas).
</div>
</body></html>
"""

SEC_2 = r"""<!DOCTYPE html>
<html lang="es"><body>
<h2>2. Barra Superior (Shell) y Cinta Operativa de RADAR</h2>
<p>Antes de leer los gráficos, estos controles definen el alcance territorial, geométrico y de seguridad de toda la pantalla:</p>

<table>
  <colgroup><col style="width:24%;"/><col style="width:37%;"/><col style="width:39%;"/></colgroup>
  <tr><td class="th-cell">Control en Pantalla</td><td class="th-cell">Qué significa</td><td class="th-cell">Cómo afecta el cálculo en vivo</td></tr>
  <tr>
    <td><b>Vistas: Mapa SIG | Vista Dividida | Dashboard</b></td>
    <td>Conmuta el espacio entre mapa completo (12 cols), vista simultánea (6+6 cols) o solo analítica.</td>
    <td>No altera los datos ni los filtros activos; solo reorganiza el diseño visual.</td>
  </tr>
  <tr>
    <td><b>Ámbito + Buscador 340 Mun</b></td>
    <td>Chips rápidos para pilotos (<code>1607</code> Carchá, <code>1909</code> La Unión, <code>2211</code> Quesada) y selector de los <code>340</code> municipios.</td>
    <td>Filtra <code>rh.cod_mun = ANY(cod_muns)</code> (<b>Hard Scope</b>), permitiendo seleccionar 1 o varios municipios a la vez.</td>
  </tr>
  <tr>
    <td><b>Buffer (− valor +) [m | km]</b></td>
    <td>Radio de proximidad alrededor del borde de cada polígono de amenaza (<code>0</code> a <code>25,000 m</code>).</td>
    <td>Si <code>buffer = 0</code>: solo hogares dentro del polígono (<code>NUCLEO</code> vía <code>ST_Intersects</code>). Si <code>buffer &gt; 0</code>: amplía con <code>ST_DWithin</code>; los puntos en el anillo quedan como <code>BUFFER</code>.</td>
  </tr>
  <tr>
    <td><b>Evento Rector</b></td>
    <td>Evento de emergencia activo registrado en <code>public.eventos_emergencia</code>.</td>
    <td>Asocia las exportaciones, el Sello Forense y los congelamientos (<code>snapshots</code>) al identificador del evento.</td>
  </tr>
  <tr>
    <td><b>Rol RBAC + Institución</b></td>
    <td>Simula en vivo los 4 perfiles de seguridad (<code>visualizador</code>, <code>analista_tecnico</code>, <code>validador_pii</code>, <code>admin</code>).</td>
    <td><code>visualizador</code> oculta puntos individuales del mapa, filas nominales LPA-V y CSV/GPKG nominal. <code>analista_tecnico</code> aísla trazos propios entre <code>MIDES</code> y <code>CONRED</code>.</td>
  </tr>
  <tr>
    <td><b>Habilitar PII (TTL 15m)</b></td>
    <td>Disponible solo en <code>validador_pii</code> tras ingresar número de oficio y motivo.</td>
    <td>Desbloquea nombres y CUI de adultos durante 15 minutos con auditoría obligatoria. <b>Menores de edad</b> mantienen siempre el Doble Candado Ley PINA: <code>PROTEGIDO LEY PINA</code> / <code>****MENOR****</code>.</td>
  </tr>
  <tr>
    <td><b>Estrato: pmt_clas / nbi_clas / ipm_mix</b></td>
    <td>Base socioeconómica usada para puntuar la vulnerabilidad en T0.</td>
    <td>Cambia cómo el <code>DynamicFormulaEngine</code> clasifica <i>Pobreza Extrema</i>, <i>Pobreza</i> y <i>No Pobre</i> en cada hogar.</td>
  </tr>
  <tr>
    <td><b>Congelar Corte (Snapshot)</b></td>
    <td>Botón ámbar en la cinta RADAR (<code>/api/radar/snapshots/freeze</code>).</td>
    <td>Guarda una fotografía inmutable de hogares, estrato y puntaje LPA-V en <code>cortes_radar</code> y <code>cortes_radar_hogares</code> para trazabilidad histórica.</td>
  </tr>
</table>
</body></html>
"""

SEC_3 = r"""<!DOCTYPE html>
<html lang="es"><body>
<h2>3. Cómo se Calcula cada Elemento del Dashboard</h2>

<h3>3.1 Motor de Fórmula Dinámica LPA-V (<code>DynamicFormulaEngine</code>)</h3>
<p>Debajo del mapa encuentras 7 casillas numéricas que recalculan al instante el <b>Índice de Priorización LPA-V (0 a 100 pts)</b> de cada hogar expuesto y reordenan la tabla descendente:</p>

<div class="formula">
1) Normalización automática (si un hogar NO es agrícola, w_cultivo pasa a 0 para ese hogar):<br/>
&nbsp;&nbsp;&nbsp;peso_normalizado[i] = max(0, peso[i]) / SUMA(todos los pesos activos)<br/><br/>
2) Puntajes base de entrada por cada componente (escala 0..100):<br/>
&nbsp;&nbsp;&nbsp;• Amenaza (sev_pts): ALTA = 95 | MEDIA = 65 | BAJA = 35<br/>
&nbsp;&nbsp;&nbsp;• Estrato RSH (pob_pts): Pobreza Extrema = 96 | Pobreza = 68 | No Pobre = 30<br/>
&nbsp;&nbsp;&nbsp;• RAI Vivienda [Demo] (viv_pts): valor de rai_vivienda_demo (0..100)<br/>
&nbsp;&nbsp;&nbsp;• Cultivos [Demo] (cult_pts): min(100, 45 + ha_cultivo_demo * 26) si es_agricola_demo=true; si no 0<br/>
&nbsp;&nbsp;&nbsp;• Jefatura Femenina [Demo] (jef_pts): 100 si jefatura_femenina_demo &gt; 0; si no 0<br/>
&nbsp;&nbsp;&nbsp;• Discapacidad [Demo] (disc_pts): 100 si personas_discapacidad_demo &gt; 0; si no 0<br/><br/>
3) Suma ponderada y Factor de Traslape (cooc_factor, default 1.15):<br/>
&nbsp;&nbsp;&nbsp;score_base = sev*nwA + pob*nwP + viv*nwV + cult*nwC + jef*nwJF + disc*nwD<br/>
&nbsp;&nbsp;&nbsp;Si el hogar recibe &gt;= 2 amenazas distintas: score_base = score_base * cooc_factor<br/>
&nbsp;&nbsp;&nbsp;LPA-V_final = round(min(100.0, score_base), 2)
</div>

<p><b>Criterio de Estrato Combinado (<code>ipm_mix</code>):</b> Es <i>Pobreza Extrema</i> si <code>pmt_clas='Pobreza Extrema'</code> o si (<code>nbi_clas='Pobreza Extrema'</code> e <code>ipm_clas</code> inicia con <code>Pobre</code>); es <i>Pobreza</i> si cualquiera de PMT, NBI o IPM indica pobreza; en otro caso es <i>No Pobre</i>.</p>

<h3>3.2 Las 6 Tarjetas KPI Superiores</h3>
<table>
  <colgroup><col style="width:24%;"/><col style="width:33%;"/><col style="width:43%;"/></colgroup>
  <tr><td class="th-cell">Tarjeta KPI</td><td class="th-cell">Qué significa</td><td class="th-cell">Fórmula exacta en el sistema</td></tr>
  <tr>
    <td><b>1. Hogares SIG (rsh_hogares)</b></td>
    <td>Total único de hogares afectados (y población real) desglosados en Núcleo directo vs. Anillo Buffer.</td>
    <td><code>hogares_unicos = COUNT(DISTINCT hogar_id)</code>; <code>personas_unicas = SUM(personas_reales)</code> tras <code>JOIN rsh_personas</code>. Es <code>NUCLEO</code> si toca 1+ polígono sin buffer; si solo entra por radio, es <code>BUFFER</code>.</td>
  </tr>
  <tr>
    <td><b>2. Traslape Multi-Amenaza</b></td>
    <td>Hogares expuestos a 2 o más tipos distintos de amenaza a la vez (ej. Inundación + Deslizamiento).</td>
    <td>Subconjunto con <code>CARDINALITY(amenazas) &gt;= 2</code>. Muestra hogares, personas reales y el factor <code>x cooc_factor</code> vigente.</td>
  </tr>
  <tr>
    <td><b>3. Cultivos ST_Intersection [Demo]</b></td>
    <td>Superficie agrícola cortada geométricamente por la unión de amenazas activas (+ buffer).</td>
    <td><code>ha = SUM(ST_Area(ST_Intersection(c.geom, au.geom))) / 10000</code>; <code>mz = ha x 1.43115</code>; porcentaje respecto al área total agrícola del ámbito.</td>
  </tr>
  <tr>
    <td><b>4. Capacidad Esfera vs Demanda</b></td>
    <td>Balance entre plazas seguras en <code>albergues_merc</code> locales y personas expuestas totales.</td>
    <td>Suma <code>capacidad_esfera</code> solo de albergues locales con <code>NOT ST_Intersects(albergue, amenaza)</code>. <code>déficit = max(0, personas_unicas - capacidad_apta)</code>. Si &gt; 0 lanza alerta morada.</td>
  </tr>
  <tr>
    <td><b>5. Comunidades Aisladas</b></td>
    <td>Comunidades críticas que pierden ruta terrestre hacia un albergue seguro bajo amenaza alta.</td>
    <td>Cuenta rutas del top 5 por municipio piloto con estado <code>COMUNIDAD_AISLADA_SIN_RUTA_TERRESTRE</code> tras excluir de <code>pgr_dijkstra</code> tramos <code>NOT es_puente</code> bajo severidad <code>ALTA</code>.</td>
  </tr>
  <tr>
    <td><b>6. Limítrofes Salvados (Hard Scope)</b></td>
    <td>Hogares con <code>cod_mun</code> del municipio cuyas coordenadas caen fuera del polígono censal INE, más LPA-V promedio.</td>
    <td>Cuenta expuestos con <code>fuera_censo_m &gt; 0</code> (no perdidos por cruce poligonal). <code>LPA-V Promedio = SUM(lpav) / hogares_unicos</code>.</td>
  </tr>
</table>

<h3>3.3 Paneles 1, 2 y 3 del Dashboard</h3>
<ul>
  <li><b>Panel 1 — Cuadratura Multi-Amenaza (∑ = 100%) y Poblados:</b>
    <ul>
      <li><i>Tarjetas de Severidad (▲ Alta, ◆ Media, ● Baja):</i> Cada hogar toma la severidad más alta entre las amenazas que lo tocan (<code>MAX(sev_rank)</code>). Haz clic en una tarjeta para filtrar todo el dashboard y tabla por esa severidad (clic de nuevo para limpiar).</li>
      <li><i>Gráfico de Barras Horizontales (ECharts):</i> Divide el 100% de los <code>hogares_unicos</code> en categorías <b>mutuamente excluyentes</b>: <code>Solo Deslizamiento</code>, <code>Solo Inundación</code>, <code>Solo Sequía</code>, <code>Solo Sismo</code> y <code>Traslape Multi-Amenaza (&gt;=2)</code>. La etiqueta muestra el neto exclusivo y entre paréntesis el <i>bruto</i> (hogares totales que tocan ese fenómeno incluyendo traslapes).</li>
      <li><i>Drill-Down por Llave Compuesta (<code>ig6_cod_poblado</code>):</i> Lista comunidades expuestas ordenadas por hogares. Al hacer clic en una comunidad, filtras KPIs, sumarizador y tabla LPA-V exclusivamente para ese lugar poblado.</li>
    </ul>
  </li>
  <li><b>Panel 2 — Albergues, Rutas Multimodales y Red Médica:</b>
    <ul>
      <li><i>Alertas automáticas:</i> Avisa en rojo si existe comunidad aislada (<code>pgr_dijkstra</code>) y en morado si hay <code>DEFICIT_CAPACIDAD_ALBERGUES</code>.</li>
      <li><i>Rutas Multimodales:</i> Combina caminata campo-traviesa (<code>3.5 km/h</code> del centroide comunitario al nodo vial más cercano + del nodo final al albergue) más tiempo sobre la red <code>v_caminos_ruteo_pilotos</code>: <code>t_min = ((off_orig_m + off_dest_m) / 1000 / 3.5 x 60) + agg_cost_pgr_dijkstra</code>.</li>
      <li><i>Albergues Deduplicados:</i> Un mismo edificio escolar con varias jornadas MINEDUC se unificó en 1 registro físico en <code>albergues_merc</code> (<code>registros_mineduc_fusionados</code> indica cuántas fichas se unieron). Verde <code>✓ X pl.</code> = apto; Rojo <code>✕ Riesgo</code> = dentro de amenaza. Considera además albergues de apoyo vecinos hasta <code>1,500 m</code> del municipio.</li>
      <li><i>Red Médica de Apoyo (<code>red_medica_apoyo</code>):</i> Se muestra separada (hospitales, centros y puestos de salud) para no mezclarla con las plazas Esfera de refugios.</li>
    </ul>
  </li>
  <li><b>Panel 3 — Sumarizador Dinámico RSH (7 Operaciones):</b> Lee dinámicamente <code>public.metadatos_columnas_rsh</code> + <code>information_schema</code> y calcula sobre los hogares filtrados: <b>1. SUMA</b>, <b>2. CONTEO FILAS</b>, <b>3. CONTEO &gt; 0</b>, <b>4. PROMEDIO</b>, <b>5. MÍNIMO</b>, <b>6. MÁXIMO</b> y <b>7. % DEL TOTAL</b> (proporción de hogares con valor &gt; 0). Nota en bono social: <code>tiene_bono_social</code> es bandera por hogar (0/1), mientras <code>personas_con_bono</code> suma integrantes con bono.</li>
</ul>

<h3>3.4 Tabla LPA-V, Fichas P1 y Exportaciones con Sello Forense</h3>
<ul>
  <li><b>Drill-Down Nominal por Hogar:</b> Haz clic sobre cualquier fila de la tabla LPA-V para desplegar sus integrantes directo desde <code>public.rsh_personas</code> (sin iniciales ni CUI completo por defecto, y con doble candado Ley PINA en menores).</li>
  <li><b>Filtro de Ubicación en Tabla:</b> Aísla <code>Núcleo + Buffer</code>, <code>Solo Núcleo Directo</code>, <code>Solo +Anillo Buffer</code> o <code>Solo Traslape (&gt;=2)</code>.</li>
  <li><b>Entregables P1 y Exportadores:</b>
    <ul>
      <li><b>Ficha "Mi Comunidad" (P1):</b> Resumen comunitario en PDF o JPG 300 DPI con polígono Voronoi/ConcaveHull, expuestos, LPA-V promedio y ruta de evacuación.</li>
      <li><b>Fichas por Zona (<code>ST_Union</code>):</b> Consolida hectáreas totales con <code>ST_Union</code> por municipio/amenaza/severidad más la ficha especial de traslape multi-amenaza.</li>
      <li><b>Boleta Pre-Cargada EDAN/FIDA (<code>.xlsx</code>):</b> Libro para campo con las 3 llaves íntegras (<code>hogar_id</code>, <code>titular_personas_id</code>, <code>titular_rsh_id</code>) y lista desplegable validada <code>0..3</code> de daño en vivienda.</li>
      <li><b>PDF / JPG 300DPI / XLSX / CSV / GPKG:</b> Todos estampan el <b>Sello Forense</b> (<code>Padrón</code>, <code>Pesos</code>, <code>Estrato</code>, <code>Actor</code>, <code>Estado PII</code>, <code>UTC</code>). El CSV antepone comilla simple frente a fórmulas (<code>= + - @ |</code>). El <code>.gpkg</code> se genera con <code>ogr2ogr.exe</code> en <code>EPSG:32616</code> e incluye tabla <code>layer_styles</code> para QGIS.</li>
    </ul>
  </li>
</ul>
</body></html>
"""

SEC_4 = r"""<!DOCTYPE html>
<html lang="es"><body>
<h2>4. Cómo Interpretar el Mapa SIG (MapLibre GL JS 2D/3D)</h2>
<p>El mapa opera 100% en local con geometrías vectoriales servidas desde PostGIS. Se dibuja de abajo hacia arriba en el siguiente orden de capas:</p>

<table>
  <colgroup><col style="width:22%;"/><col style="width:24%;"/><col style="width:54%;"/></colgroup>
  <tr><td class="th-cell">Capa en el Mapa</td><td class="th-cell">Simbología y Color</td><td class="th-cell">Qué representa y cómo leerla</td></tr>
  <tr>
    <td><b>Municipios</b></td>
    <td><b style="color:#38bdf8;">■</b> Línea punteada celeste</td>
    <td>Límite censal oficial de <code>territorio_municipios</code> para los municipios seleccionados en el ámbito.</td>
  </tr>
  <tr>
    <td><b>Lugares Poblados</b></td>
    <td><b style="color:#818cf8;">■</b> Contorno índigo suave</td>
    <td>Polígonos comunitarios generados por <i>ConcaveHull + 75 m</i>, o por <i>Voronoi recortado + 75 m</i> en aldeas con menos de 3 puntos.</td>
  </tr>
  <tr>
    <td><b>Cultivos [Demo]</b></td>
    <td><b style="color:#10b981;">■</b> Relleno verde esmeralda</td>
    <td>Parcelas agrícolas demostrativas (<code>cultivos_demo</code>); donde se superponen con amenaza roja/naranja ocurre pérdida medida en <code>ha/mz</code>.</td>
  </tr>
  <tr>
    <td><b>Ríos</b></td>
    <td><b style="color:#38bdf8;">■</b> Línea continua azul cielo</td>
    <td>Red hidrográfica real de <code>public.rios</code> recortada al municipio activo para contextualizar crecidas.</td>
  </tr>
  <tr>
    <td><b>Anillo de Buffer</b></td>
    <td><b style="color:#f97316;">■</b> Contorno naranja discontinuo</td>
    <td>Solo aparece si <code>Buffer &gt; 0</code>. Representa el anillo externo <code>ST_Difference(ST_Buffer(amenaza, buffer), amenaza)</code>.</td>
  </tr>
  <tr>
    <td><b>Polígonos de Amenaza</b></td>
    <td><b style="color:#e11d48;">■</b> ALTA &nbsp;<b style="color:#ea580c;">■</b> MEDIA &nbsp;<b style="color:#2563eb;">■</b> BAJA</td>
    <td>Zonas de amenaza oficiales (<code>amenazas_escenarios</code>) más los trazos propios/aprobados de usuario (<code>trazos_amenaza_usuario</code>).</td>
  </tr>
  <tr>
    <td><b>Hotspots H3 (3D)</b></td>
    <td><b style="color:#38bdf8;">■</b> &rarr; <b style="color:#f59e0b;">■</b> &rarr; <b style="color:#e11d48;">■</b> Hexágonos 3D</td>
    <td>Malla hexagonal Uber H3 resolución 7. Cuanto más alto y rojo es el prisma, mayor concentración de hogares expuestos tiene (<code>altura = min(3500, hogares x 18)</code>). Visible en 3D o siempre para rol <code>visualizador</code>.</td>
  </tr>
  <tr>
    <td><b>Viviendas (Puntos RSH)</b></td>
    <td>Puntos pequeños con borde blanco</td>
    <td>Hogares expuestos de <code>rsh_hogares</code> coloreados por severidad dominante (máx. 2,500 en render simultáneo). <b>Ocultos</b> automáticamente para el rol <code>visualizador</code>.</td>
  </tr>
  <tr>
    <td><b>Red Médica de Apoyo</b></td>
    <td><b style="color:#14b8a6;">●</b> Círculo turquesa medio</td>
    <td>Hospitales, CAIMI, centros y puestos de salud de <code>red_medica_apoyo</code> (independientes de albergues).</td>
  </tr>
  <tr>
    <td><b>Albergues (Semáforo)</b></td>
    <td><b style="color:#0d9488;">●</b> Apto &nbsp;|&nbsp; <b style="color:#dc2626;">●</b> En Riesgo</td>
    <td>Planteles deduplicados de <code>albergues_merc</code>. <b>Tip interactivo:</b> haz clic sobre un albergue para abrir un popup con el plantel, estado (<i>APTO / EN RIESGO</i>), plazas Esfera y fichas MINEDUC fusionadas.</td>
  </tr>
</table>

<p><b>Controles del HUD del Mapa:</b> Arriba a la izquierda filtras la vista por tipo de amenaza (<i>Multi-Amenaza, Inundación, Deslizamiento, Sequía</i>). Arriba a la derecha alternas entre <b>3D + Hotspots H3</b> (inclinación 48°) y <b>2D Cenital (0°)</b>. Para rotar o inclinar en 3D mantén presionado clic derecho + arrastrar o usa los controles de la esquina inferior derecha.</p>
</body></html>
"""

SEC_4B = r"""<!DOCTYPE html>
<html lang="es"><body>
<h2>5. Cómo Dibujar Áreas para Cálculo en Tiempo Real</h2>
<p>En la esquina superior izquierda del mapa aparece el panel <b>4 MODOS DIBUJO SIG</b> (habilitado para <code>analista_tecnico</code>, <code>validador_pii</code> y <code>admin</code>). Al elegir cualquier herramienta de dibujo, el mapa realiza una <b>auto-nivelación a 2D cenital (<code>pitch = 0°</code>)</b> para evitar errores de paralaje al marcar vértices.</p>

<h3>Paso a paso para trazar y recalcular al instante</h3>
<ol>
  <li><b>Ajusta los parámetros antes de cerrar el trazo:</b> En el HUD superior elige el tipo de amenaza que vas a trazar (si está en <i>Multi-Amenaza</i> se guarda como <code>INUNDACION</code>), arriba define el radio de <b>Buffer</b> deseado, y en el panel izquierdo escoge:
    <ul>
      <li><b>Persistencia:</b> <code>Temporal</code> (simulación rápida de escritorio) o <code>Permanente</code>.</li>
      <li><b>Severidad:</b> <code>▲ Alta</code>, <code>◆ Media</code> o <code>● Baja</code>.</li>
    </ul>
  </li>
  <li><b>Elige uno de los 4 modos de dibujo SIG:</b>
    <ul>
      <li><b>1. Polígono Regular:</b> Haz <b>1 clic</b> en una esquina y <b>1 clic</b> en la esquina opuesta. Al segundo clic se cierra el rectángulo y se envía automáticamente.</li>
      <li><b>2. Irregular (ST_IsSimple):</b> Haz clic vértice por vértice (mínimo 3 puntos) y pulsa el botón verde <b>✓ Cerrar (N pts)</b>. El backend valida topología con <code>is_simple</code> para rechazar polígonos que se auto-crucen.</li>
      <li><b>3. Punto X/Y + Buffer:</b> Haz <b>1 clic</b> directo en el mapa <i>o</i> pulsa <b>Ingresar X/Y Exacto</b> para digitar coordenadas en CRS <b>WGS84</b> (Lon/Lat) o <b>UTM 16N</b> (X/Y en metros). Se proyecta un círculo de radio = <code>max(50 m, buffer activo)</code>.</li>
      <li><b>4. Falla/Línea + Buffer:</b> Haz clic en 2 o más vértices (río, carretera o falla) y pulsa <b>✓ Cerrar (N pts)</b>. Se convierte en un corredor con ancho = <code>max(50 m, buffer activo)</code>.</li>
    </ul>
  </li>
  <li><b>Recálculo en tiempo real:</b> El trazo se transforma a <code>EPSG:32616</code>, se valida con <code>ST_MakeValid</code>, se inserta en <code>public.trazos_amenaza_usuario</code>, se audita en la bitácora <code>APPEND-ONLY</code> y de inmediato recarga mapa y dashboard (KPIs, H3, cuadratura, albergues, sumarizador y tabla LPA-V).</li>
</ol>

<div class="card-warn">
  <b>Gobernanza y borrado de trazos:</b> Si dibujas como <code>analista_tecnico</code>, el trazo nace como <code>PROPUESTA</code>: <b>solo tu institución (MIDES o CONRED)</b> lo ve en sus cálculos hasta que un <code>admin</code> lo apruebe a <code>VIGENTE</code> (en <i>Importador / Cuarentena &rarr; 4. Trazos y Capas de Usuario</i>). Debajo de los 4 modos aparece la lista de trazos recientes con <code>✕</code> para borrarlos; el servidor bloquea con HTTP <code>403</code> si una institución intenta borrar trazos de otra.
</div>
</body></html>
"""

SEC_5 = r"""<!DOCTYPE html>
<html lang="es"><body>
<h2>6. Cómo Conectar un Servicio WFS Externo a RADAR</h2>
<p>En RADAR existen <b>tres vías reales y soportadas</b> para conectar capas vectoriales provenientes de un servidor WFS externo (INSIVUMEH, SE-CONRED, IGN, municipalidades o un GeoServer institucional):</p>

<h3>Vía 1: Desde el navegador vía Importador / Cuarentena (Sin programar)</h3>
<p>El modal <b>Importador / Cuarentena</b> acepta <code>.geojson</code>, <code>.gpkg</code>, <code>.zip</code> (Shapefile), <code>.xlsx</code> y <code>.csv</code>. Para traer una capa desde cualquier WFS externo:</p>
<ol>
  <li>Descarga la capa con una petición OGC WFS <code>GetFeature</code> pidiendo GeoJSON desde tu navegador o QGIS:
<div class="codeblock">https://SERVIDOR_EXTERNO/geoserver/ows?service=WFS&amp;version=2.0.0
  &amp;request=GetFeature&amp;typeNames=ESPACIO:NOMBRE_CAPA
  &amp;outputFormat=application/json&amp;srsName=EPSG:4326</div>
  </li>
  <li>Guarda el archivo como <code>amenaza_externa.geojson</code> (si el servicio solo da GML/Shapefile, usa <code>outputFormat=SHAPE-ZIP</code> o exporta desde QGIS a <code>.gpkg</code> / <code>.geojson</code>).</li>
  <li>En MERC, abre <b>Importador / Cuarentena</b> &rarr; sección <i>2. Subir Capa</i>, elige la entidad (<code>AMENAZAS</code>) y selecciona el archivo.</li>
  <li><b>Reglas automáticas de mapeo y cuarentena:</b>
    <ul>
      <li><code>.geojson/.json</code> se interpreta como <code>EPSG:4326</code> y <code>.gpkg/.zip</code> se transforma automáticamente con <code>ogr2ogr.exe -t_srs EPSG:32616</code>.</li>
      <li>Propiedades leídas por <code>spatial_importer.py</code>: fenómeno (<code>tipo_amenaza</code> o <code>TIPO_FEN</code>: <code>INUNDACION</code>, <code>DESLIZAMIENTO</code>, <code>SEQUIA</code>, <code>SISMO</code>; default <code>INUNDACION</code>), severidad (<code>nivel_severidad</code> o <code>NIV_RIESGO</code>: <code>ALTA</code>, <code>MEDIA</code>, <code>BAJA</code>; default <code>MEDIA</code>) y etiqueta (<code>nombre</code>).</li>
      <li>Geometrías nulas o vacías pasan a <code>public.cuarentena_importacion</code> (descargable en CSV) sin detener los registros válidos.</li>
    </ul>
  </li>
</ol>

<h3>Vía 2: Conexión Directa WFS &rarr; RADAR por Línea de Comandos (Automática)</h3>
<p>Este servidor tiene instalado GDAL/OGR en <code>C:\Program Files\PostgreSQL\18\bin\ogr2ogr.exe</code> con el driver nativo <code>WFS:</code>. Puedes descargar directamente un WFS externo reproyectado a <code>EPSG:32616</code> y enviarlo al endpoint <code>POST /api/importer/upload</code>:</p>
<div class="codeblock">REM Descargar capa desde WFS externo directo a GeoPackage UTM 16N (EPSG:32616)
"C:\Program Files\PostgreSQL\18\bin\ogr2ogr.exe" -f GPKG ^
  -t_srs EPSG:32616 -nln amenaza_wfs wfs_externo.gpkg ^
  "WFS:https://SERVIDOR_EXTERNO/geoserver/wfs" "ESPACIO:NOMBRE_CAPA"</div>

<p>O automatizar descarga WFS + ingesta directa en tiempo real a RADAR con Python:</p>
<div class="codeblock">import httpx

# 1. Consultar GetFeature en GeoJSON (filtrando opcionalmente por bbox en WGS84)
wfs_url = "https://SERVIDOR_EXTERNO/geoserver/ows"
params = {
    "service": "WFS", "version": "2.0.0", "request": "GetFeature",
    "typeNames": "conred:amenaza_inundacion", "outputFormat": "application/json",
    "srsName": "EPSG:4326", "bbox": "-89.60,14.80,-89.10,15.10,EPSG:4326"
}
geojson_bytes = httpx.get(wfs_url, params=params, timeout=30).raise_for_status().content

# 2. Autenticarse en MERC (admin -> VIGENTE inmediato; analista -> PROPUESTA)
tok = httpx.post("http://127.0.0.1:8000/api/auth/demo-switch", json={"username": "admin.central"}).json()["access_token"]

# 3. Subir directo al UniversalSpatialImporter (proyecta a 32616 y recalcula RADAR)
r = httpx.post(
    "http://127.0.0.1:8000/api/importer/upload",
    headers={"Authorization": f"Bearer {tok}"},
    data={"entidad": "AMENAZAS"},
    files={"file": ("wfs_conred.geojson", geojson_bytes, "application/geo+json")},
)
print(r.json())  # -&gt; lote_id, validos, cuarentena, estado='VIGENTE'</div>

<div class="card-sec">
  <b>Límite actual por archivo en el importador:</b> La función <code>process_uploaded_layer</code> procesa hasta <b>200 features por carga</b> (<code>features[:200]</code>). Si el servicio WFS externo devuelve más de 200 polígonos a nivel nacional, filtra primero la descarga usando <code>&amp;bbox=...</code> o <code>&amp;CQL_FILTER=cod_mun='1909'</code> para traer solo la zona de trabajo.
</div>

<h3>Vía 3: Proxy OGC Autenticado para GeoServer (<code>/api/geoserver/wfs</code>)</h3>
<p>Si también deseas conectar el proxy de seguridad del backend (<code>c:\IA\MERC\backend\app\routers\geoserver_proxy.py</code>) hacia un GeoServer externo que publique tus capas:</p>
<ol>
  <li>Antes de iniciar el servidor, configura la variable de entorno <code>MERC_GEOSERVER_URL</code> con la URL base de tu GeoServer (por defecto apunta a <code>http://127.0.0.1:8080/geoserver</code>):
<div class="codeblock">set MERC_GEOSERVER_URL=https://tu-geoserver-externo.gob.gt/geoserver</div>
  </li>
  <li>Cada consulta a <code>GET /api/geoserver/wfs?...</code> o <code>/api/geoserver/wms?...</code> exige token JWT válido, bloquea con HTTP <code>403</code> cualquier acceso a <code>rsh_personas</code> o <code>usuarios_merc</code> e inyecta automáticamente <code>CQL_FILTER = cod_mun IN (...)</code> limitado a los municipios autorizados del usuario.</li>
  <li>Para exponer datos del padrón desde GeoServer hacia clientes SIG externos (QGIS), publica exclusivamente la vista sin PII <code>public.vw_geoserver_rsh_hogares_sin_pii</code> bajo el rol de solo lectura <code>merc_geoserver_ro</code>.</li>
</ol>
</body></html>
"""


def render_pdf() -> None:
    os.makedirs(os.path.dirname(OUTPUT_PDF), exist_ok=True)
    fecha = datetime.now().strftime("%Y-%m-%d %H:%M")
    sections = [
        SEC_1.replace("__FECHA__", fecha),
        SEC_2,
        SEC_3,
        SEC_4,
        SEC_4B,
        SEC_5,
    ]
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (40, 52, -40, -48)

    raw_buf = io.BytesIO()
    writer = pymupdf.DocumentWriter(raw_buf)
    for sec_html in sections:
        story = pymupdf.Story(html=sec_html, user_css=CSS)
        more = 1
        while more:
            dev = writer.begin_page(mediabox)
            more, _ = story.place(where)
            story.draw(dev)
            writer.end_page()
    writer.close()

    doc = pymupdf.open("pdf", raw_buf.getvalue())
    total_pages = len(doc)
    for idx, page in enumerate(doc, start=1):
        if idx > 1:
            page.insert_text(
                pymupdf.Point(40, 28),
                "PLATAFORMA MERC V1.1 · MANUAL TÉCNICO-OPERATIVO FASE 1 RADAR",
                fontsize=7.5,
                fontname="helv",
                color=(0.35, 0.45, 0.58),
            )
            page.draw_line(
                pymupdf.Point(40, 34),
                pymupdf.Point(555, 34),
                color=(0.75, 0.85, 0.94),
                width=0.7,
            )

        page.draw_line(
            pymupdf.Point(40, 804),
            pymupdf.Point(555, 804),
            color=(0.80, 0.85, 0.90),
            width=0.6,
        )
        page.insert_text(
            pymupdf.Point(40, 817),
            "EPSG:32616 · localhost:5433/merc · Regla Dual: rsh_hogares + JOIN rsh_personas",
            fontsize=7.5,
            fontname="helv",
            color=(0.39, 0.45, 0.55),
        )
        page.insert_text(
            pymupdf.Point(500, 817),
            f"Página {idx} de {total_pages}",
            fontsize=7.5,
            fontname="helv",
            color=(0.39, 0.45, 0.55),
        )

    doc.save(OUTPUT_PDF, garbage=4, deflate=True)
    doc.close()
    size_kb = os.path.getsize(OUTPUT_PDF) / 1024.0
    print(f"PDF generado OK: {OUTPUT_PDF} | paginas={total_pages} | tamano={size_kb:.1f} KB")


if __name__ == "__main__":
    render_pdf()
