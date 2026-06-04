import streamlit as st
import requests
import xml.etree.ElementTree as ET
import pandas as pd
from urllib.parse import urljoin
import time

# ─── CONFIG ───────────────────────────────────────────────────────────────────
st.set_page_config(
    page_title="Analizador Catálogo PrestaShop",
    page_icon="🛒",
    layout="wide",
)

st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;600;700&display=swap');
    html, body, [class*="css"] { font-family: 'Space Grotesk', sans-serif; }
    .metric-card {
        background: linear-gradient(135deg, #1e3a5f 0%, #0d1b2a 100%);
        border: 1px solid #2d5a8e;
        border-radius: 12px;
        padding: 1.2rem 1.5rem;
        color: white;
    }
    .metric-card h3 { margin: 0; font-size: 2rem; color: #4fc3f7; }
    .metric-card p  { margin: 0; font-size: 0.85rem; color: #90caf9; }
    .tag-active   { background:#1b5e20; color:#a5d6a7; padding:2px 8px; border-radius:20px; font-size:0.8rem; }
    .tag-inactive { background:#4a1010; color:#ef9a9a; padding:2px 8px; border-radius:20px; font-size:0.8rem; }
</style>
""", unsafe_allow_html=True)

# ─── HELPERS ──────────────────────────────────────────────────────────────────

def ps_get(base_url: str, api_key: str, resource: str, params: dict = None) -> ET.Element | None:
    """Llama a la Webservice API de PrestaShop y devuelve el XML raíz."""
    url = urljoin(base_url.rstrip("/") + "/", f"api/{resource}")
    default_params = {"output_format": "XML", "display": "full"}
    if params:
        default_params.update(params)
    try:
        r = requests.get(url, auth=(api_key, ""), params=default_params, timeout=30)
        r.raise_for_status()
        return ET.fromstring(r.content)
    except requests.exceptions.HTTPError as e:
        st.error(f"Error HTTP {e.response.status_code}: comprueba la URL y la clave API.")
        return None
    except requests.exceptions.ConnectionError:
        st.error("No se puede conectar. Verifica la URL de la tienda.")
        return None
    except ET.ParseError:
        st.error("La respuesta no es XML válido.")
        return None


def get_categories(base_url: str, api_key: str) -> dict:
    """Devuelve {id: nombre} de todas las categorías."""
    root = ps_get(base_url, api_key, "categories", {"display": "[id,name]"})
    if root is None:
        return {}
    cats = {}
    for cat in root.findall(".//category"):
        cid  = cat.findtext("id", "")
        name_el = cat.find(".//name/language")
        name = name_el.text if name_el is not None else f"Cat {cid}"
        if cid:
            cats[cid] = name
    return cats


def get_products(base_url: str, api_key: str, active_only: bool, category_ids: list[str]) -> pd.DataFrame:
    """Descarga productos aplicando filtros básicos y devuelve un DataFrame."""
    params = {}
    if active_only:
        params["filter[active]"] = "1"
    if category_ids:
        # Filtramos por id_category_default (puede ampliarse con associations)
        cat_filter = "|".join(category_ids)
        params["filter[id_category_default]"] = f"[{cat_filter}]"

    with st.spinner("Descargando productos desde PrestaShop…"):
        root = ps_get(base_url, api_key, "products", params)

    if root is None:
        return pd.DataFrame()

    rows = []
    products_el = root.findall(".//product")

    progress = st.progress(0, text="Procesando productos…")
    total = len(products_el)

    for i, prod in enumerate(products_el):
        # Nombre (primer idioma disponible)
        name_el = prod.find(".//name/language")
        name = name_el.text.strip() if name_el is not None and name_el.text else ""

        # Descripción corta
        desc_el = prod.find(".//description_short/language")
        desc = desc_el.text.strip() if desc_el is not None and desc_el.text else ""
        desc = desc[:120] + "…" if len(desc) > 120 else desc

        # Precio
        price_txt = prod.findtext("price", "0")
        try:
            price = float(price_txt)
        except ValueError:
            price = 0.0

        # Precio con descuento
        price_red_txt = prod.findtext("price_reduction_percent", "0") or "0"

        # Stock
        qty_txt = prod.findtext(".//associations/stock_availables/stock_available/quantity", "")
        try:
            qty = int(qty_txt)
        except (ValueError, TypeError):
            qty = None

        rows.append({
            "ID":          prod.findtext("id", ""),
            "Referencia":  prod.findtext("reference", ""),
            "Nombre":      name,
            "Activo":      prod.findtext("active", "0") == "1",
            "ID Categoría":prod.findtext("id_category_default", ""),
            "Precio (€)":  price,
            "Stock":       qty,
            "Desc. corta": desc,
            "Fabricante":  prod.findtext("id_manufacturer", ""),
            "Peso (kg)":   prod.findtext("weight", ""),
            "EAN13":       prod.findtext("ean13", ""),
            "Referencia fabricante": prod.findtext("manufacturer_name", ""),
        })

        if i % 20 == 0 or i == total - 1:
            progress.progress(min((i + 1) / max(total, 1), 1.0), text=f"Procesando {i+1}/{total}…")

    progress.empty()
    df = pd.DataFrame(rows)
    return df


# ─── UI ───────────────────────────────────────────────────────────────────────

st.title("🛒 Analizador de Catálogo PrestaShop")
st.caption("Conecta tu tienda vía Webservice API y analiza tu catálogo al instante.")

# ── Sidebar: conexión
with st.sidebar:
    st.header("⚙️ Conexión")
    base_url = st.text_input("URL de la tienda", placeholder="https://mitienda.com/")
    api_key  = st.text_input("Clave Webservice", type="password", placeholder="ABCDEF1234567890…")
    st.divider()

    connect_btn = st.button("🔗 Conectar y cargar categorías", use_container_width=True)

    # Estado de conexión en session
    if "categories" not in st.session_state:
        st.session_state.categories = {}
    if "connected" not in st.session_state:
        st.session_state.connected = False

    if connect_btn:
        if not base_url or not api_key:
            st.warning("Introduce URL y clave API.")
        else:
            with st.spinner("Conectando…"):
                cats = get_categories(base_url, api_key)
            if cats:
                st.session_state.categories = cats
                st.session_state.connected  = True
                st.session_state.base_url   = base_url
                st.session_state.api_key    = api_key
                st.success(f"✅ Conectado — {len(cats)} categorías")
            else:
                st.error("No se obtuvieron categorías.")

    st.divider()
    st.header("🔍 Filtros")

    active_only = st.toggle("Solo productos activos", value=True)

    selected_cats = []
    if st.session_state.connected and st.session_state.categories:
        cat_options = {v: k for k, v in st.session_state.categories.items()}  # nombre→id
        selected_names = st.multiselect(
            "Filtrar por categorías",
            options=sorted(cat_options.keys()),
            placeholder="Todas las categorías"
        )
        selected_cats = [cat_options[n] for n in selected_names]

    load_btn = st.button("📥 Cargar productos", use_container_width=True, type="primary",
                         disabled=not st.session_state.connected)

# ── Main: resultados
if "df" not in st.session_state:
    st.session_state.df = pd.DataFrame()

if load_btn:
    df = get_products(
        st.session_state.base_url,
        st.session_state.api_key,
        active_only,
        selected_cats
    )
    df["Categoría"] = df["ID Categoría"].map(st.session_state.categories).fillna(df["ID Categoría"])
    st.session_state.df = df

df = st.session_state.df

if df.empty:
    st.info("👈 Conecta tu tienda y pulsa **Cargar productos** para empezar.")
    st.stop()

# ── KPIs
total    = len(df)
activos  = df["Activo"].sum()
sin_stock = (df["Stock"] == 0).sum() if "Stock" in df.columns else 0
precio_medio = df["Precio (€)"].mean()

c1, c2, c3, c4 = st.columns(4)
kpis = [
    (c1, "Total productos",     total,                  "en el resultado actual"),
    (c2, "Activos",             int(activos),           f"{activos/total*100:.0f}% del catálogo"),
    (c3, "Sin stock",           int(sin_stock),         "con stock = 0"),
    (c4, "Precio medio",        f"{precio_medio:.2f} €","precio base sin IVA"),
]
for col, label, val, sub in kpis:
    with col:
        st.markdown(f"""
        <div class="metric-card">
            <p>{label}</p>
            <h3>{val}</h3>
            <p>{sub}</p>
        </div>
        """, unsafe_allow_html=True)

st.divider()

# ── Gráficos
col_g1, col_g2 = st.columns(2)

with col_g1:
    st.subheader("📂 Productos por categoría")
    cat_counts = df["Categoría"].value_counts().head(20)
    st.bar_chart(cat_counts)

with col_g2:
    st.subheader("💶 Distribución de precios")
    price_df = df[df["Precio (€)"] > 0]["Precio (€)"]
    st.bar_chart(price_df.value_counts(bins=20, sort=False))

st.divider()

# ── Tabla interactiva
st.subheader("📋 Listado de productos")

# Filtro rápido por texto
search = st.text_input("🔎 Buscar por nombre o referencia", "")
view_df = df.copy()
if search:
    mask = (
        view_df["Nombre"].str.contains(search, case=False, na=False) |
        view_df["Referencia"].str.contains(search, case=False, na=False)
    )
    view_df = view_df[mask]

# Columnas visibles
display_cols = ["ID", "Referencia", "Nombre", "Activo", "Categoría", "Precio (€)", "Stock", "EAN13"]
display_cols = [c for c in display_cols if c in view_df.columns]

st.dataframe(
    view_df[display_cols],
    use_container_width=True,
    hide_index=True,
    column_config={
        "Activo":     st.column_config.CheckboxColumn("Activo"),
        "Precio (€)": st.column_config.NumberColumn("Precio (€)", format="%.2f €"),
        "Stock":      st.column_config.NumberColumn("Stock"),
    }
)

st.caption(f"Mostrando {len(view_df)} de {total} productos")

# ── Exportar
csv = view_df.to_csv(index=False).encode("utf-8")
st.download_button(
    "⬇️ Exportar a CSV",
    data=csv,
    file_name="catalogo_prestashop.csv",
    mime="text/csv",
)
