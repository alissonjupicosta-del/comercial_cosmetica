import streamlit as st
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from geopy.geocoders import Nominatim
from geopy.exc import GeocoderTimedOut, GeocoderUnavailable
import folium
from streamlit_folium import st_folium
import requests
from unidecode import unidecode
import os

# --- Configuração da Página ---
st.set_page_config(
    page_title="Cosmetica - Logistica",
    page_icon="🚚",
    layout="wide",
    initial_sidebar_state="expanded"
)

# --- Estilos CSS ---
st.markdown("""
    <style>
    .stApp {
        background-color: #F8F9FA;
        color: #31333F;
    }
    .main-header {
        font-size: 2.2rem;
        font-weight: 700;
        background: -webkit-linear-gradient(45deg, #005C97, #363795);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
        margin-bottom: 0.5rem;
    }
    .sub-header {
        font-size: 1.1rem;
        color: #666666;
        margin-bottom: 2rem;
    }
    .metric-container {
        background-color: #FFFFFF;
        padding: 1.5rem;
        border-radius: 10px;
        border-left: 5px solid #005C97;
        box-shadow: 0 2px 5px rgba(0,0,0,0.05);
        text-align: center;
    }
    .metric-value {
        font-size: 1.8rem;
        font-weight: bold;
        color: #31333F;
    }
    .metric-label {
        font-size: 0.9rem;
        color: #666666;
        text-transform: uppercase;
        letter-spacing: 1px;
    }
    div[data-testid="stExpander"] {
        background-color: #FFFFFF;
        border-radius: 10px;
        box-shadow: 0 1px 3px rgba(0,0,0,0.1);
    }
    </style>
    """, unsafe_allow_html=True)

# --- Funções de Processamento de Dados ---

def normalize_text(text):
    if isinstance(text, str):
        return unidecode(text).lower().strip()
    return ""

def load_data(uploaded_entregas, uploaded_municipios):
    # --- Processar Entregas ---
    cols_entregas = [
        "Data", "N_Pedido", "N_NF", "TV", "N_Car", "pos", "Codigo", 
        "Cliente", "Cidade", "Praca", "RCA", "Vlr_Atendido", "Peso_Total"
    ]
    
    try:
        # Tenta ler como CSV
        df = pd.read_csv(
            uploaded_entregas, 
            names=cols_entregas, 
            header=None, 
            sep=',', 
            quotechar='"',
            encoding='utf-8', # Tentar utf-8 primeiro
            on_bad_lines='skip'
        )
    except:
        # Fallback para latin1 se der erro de encoding
        uploaded_entregas.seek(0)
        df = pd.read_csv(
            uploaded_entregas, 
            names=cols_entregas, 
            header=None, 
            sep=',', 
            quotechar='"',
            encoding='latin1',
            on_bad_lines='skip'
        )

    # Limpeza de dados numéricos (R$ e formato BR 1.000,00)
    def clean_currency(x):
        if isinstance(x, str):
            return float(x.replace('R$', '').replace('.', '').replace(',', '.').strip())
        return x

    def clean_decimal_br(x):
        if isinstance(x, str):
            # Remove ponto de milhar, troca vírgula decimal por ponto
            return float(x.replace('.', '').replace(',', '.').strip())
        return x

    df['Vlr_Atendido'] = df['Vlr_Atendido'].apply(clean_currency)
    df['Peso_Total'] = df['Peso_Total'].apply(clean_decimal_br)
    
    # Converter Data
    # Ajuste: O formato no arquivo é dd/mm/yyyy
    df['Data'] = pd.to_datetime(df['Data'], format='%d/%m/%Y', errors='coerce')

    # Normalizar Cidade para Merge
    df['Cidade_Norm'] = df['Cidade'].apply(normalize_text)

    # --- Processar Municípios ---
    try:
        df_mun = pd.read_excel(uploaded_municipios)
    except:
        # Se falhar openpyxl, tentar engine default
        uploaded_municipios.seek(0)
        df_mun = pd.read_excel(uploaded_municipios)
    
    # Identificar colunas de interesse em Municipios (procurar por algo parecido com 'Município' e 'Região')
    col_cidade_mun = next((c for c in df_mun.columns if 'municip' in c.lower() or 'cidade' in c.lower()), df_mun.columns[0])
    col_regiao_mun = next((c for c in df_mun.columns if 'regi' in c.lower()), None)
    
    if col_regiao_mun:
        # Preparar para merge
        df_mun['Cidade_Norm'] = df_mun[col_cidade_mun].apply(normalize_text)
        
        # Merge
        df_final = pd.merge(df, df_mun[['Cidade_Norm', col_regiao_mun]], on='Cidade_Norm', how='left')
        df_final.rename(columns={col_regiao_mun: 'Regiao_Bipe'}, inplace=True)
        # Preencher vazios
        df_final['Regiao_Bipe'] = df_final['Regiao_Bipe'].fillna('Outros/Não Identificado')
    else:
        df_final = df
        df_final['Regiao_Bipe'] = 'Indefinida'

    return df_final


# --- Funções do Roteirizador (Existente) ---
@st.cache_data
def get_location(query):
    geolocator = Nominatim(user_agent="antigravity_router_demo_v2")
    try:
        if "brasil" not in query.lower() and "brazil" not in query.lower():
            search_query = f"{query}, Brasil"
        else:
            search_query = query
        location = geolocator.geocode(search_query, timeout=10)
        return location
    except (GeocoderTimedOut, GeocoderUnavailable):
        return None

def get_osrm_route(coordinates):
    locs = ";".join([f"{lon},{lat}" for lat, lon in coordinates])
    url = f"http://router.project-osrm.org/route/v1/driving/{locs}?overview=full&geometries=geojson"
    try:
        r = requests.get(url)
        if r.status_code == 200:
            res = r.json()
            if res.get("routes"):
                return res["routes"][0]
    except:
        pass
    return None

def calculate_distance_geopy(coord1, coord2):
    from geopy.distance import geodesic
    return geodesic(coord1, coord2).km

def optimize_route_nearest_neighbor(locations):
    if not locations: return []
    unvisited = locations[1:]
    current = locations[0]
    route = [current]
    while unvisited:
        nearest = min(unvisited, key=lambda x: calculate_distance_geopy(current['coords'], x['coords']))
        route.append(nearest)
        unvisited.remove(nearest)
        current = nearest
    return route


# --- Layout Principal ---

st.markdown('<div class="main-header">Cosmética - Logistica</div>', unsafe_allow_html=True)
st.markdown('<div class="sub-header">Gestão de Entregas & Roteirização Inteligente</div>', unsafe_allow_html=True)

# --- Upload de Arquivos (Global) ---
with st.expander("📂 Carregar Dados (Entregas e Municípios)", expanded=False):
    col_up1, col_up2 = st.columns(2)
    
    # Verificar arquivos padrão
    default_entregas = "entregas.TXT" if os.path.exists("entregas.TXT") else None
    default_municipios = "municipios_alagoas.xlsx" if os.path.exists("municipios_alagoas.xlsx") else None

    file_entregas = col_up1.file_uploader("Arquivo de Entregas (.txt)", type=["txt", "csv"])
    file_municipios = col_up2.file_uploader("Tabela de Municípios (.xlsx)", type=["xlsx"])

# Usar arquivos padrão se nada for upado
target_entregas = file_entregas if file_entregas else default_entregas
target_municipios = file_municipios if file_municipios else default_municipios

# Carregar dados globalmente
df = None
if target_entregas and target_municipios:
    try:
        df = load_data(target_entregas, target_municipios)
    except:
        pass

tab1, tab2, tab3 = st.tabs(["📊 Dashboard de Entregas", "🚚 Roteirizador", "📋 Romaneio"])

# ==========================================
# ABA 1: DASHBOARD
# ==========================================
with tab1:
    if target_entregas and target_municipios:
        try:
            # df já carregado acima
            pass
            
            # --- Filtros Sidebar (Apenas se estivermos nesta aba lógica) ---
            st.sidebar.header("🔍 Filtros do Dashboard")
            
            # Filtro Data
            min_date = df['Data'].min()
            max_date = df['Data'].max()
            
            # Se todas as datas forem NaT (erro no parse), ignorar filtro de data
            if pd.notnull(min_date) and pd.notnull(max_date):
                date_range = st.sidebar.date_input(
                    "Período",
                    value=(min_date, max_date),
                    min_value=min_date,
                    max_value=max_date
                )
            else:
                date_range = None

            # Filtro N_Car (Carregamento) - MULTISELECT
            lista_carregamento = sorted([str(x) for x in df['N_Car'].unique()])
            selected_cars = st.sidebar.multiselect(
                "Nº Carregamento",
                options=lista_carregamento,
                default=[]
            )

            # Filtro Região - MULTISELECT
            regioes = sorted(list(df['Regiao_Bipe'].dropna().unique()))
            selected_regioes = st.sidebar.multiselect(
                "Região",
                options=regioes,
                default=[]
            )
            
            # Filtro RCA - MULTISELECT
            rcas = sorted(list(df['RCA'].unique()))
            selected_rcas = st.sidebar.multiselect(
                "RCA (Vendedor)",
                options=rcas,
                default=rcas  # Todos selecionados por padrão
            )

            # --- Aplicação dos Filtros ---
            df_filtered = df.copy()
            
            if date_range and len(date_range) == 2:
                df_filtered = df_filtered[
                    (df_filtered['Data'].dt.date >= date_range[0]) & 
                    (df_filtered['Data'].dt.date <= date_range[1])
                ]
            
            # Aplicação Filtro Carregamento (multiselect)
            if selected_cars:
                df_filtered = df_filtered[df_filtered['N_Car'].astype(str).isin(selected_cars)]
            
            # Aplicação Filtro Região (multiselect)
            if selected_regioes:
                df_filtered = df_filtered[df_filtered['Regiao_Bipe'].isin(selected_regioes)]
                
            # Aplicação Filtro RCA (multiselect)
            if selected_rcas:
                df_filtered = df_filtered[df_filtered['RCA'].isin(selected_rcas)]

            # --- KPIs ---
            col_kpi1, col_kpi2, col_kpi3, col_kpi4 = st.columns(4)
            
            total_vendas = df_filtered['Vlr_Atendido'].sum()
            total_peso = df_filtered['Peso_Total'].sum()
            total_pedidos = df_filtered['N_Pedido'].nunique()
            ticket_medio = total_vendas / total_pedidos if total_pedidos > 0 else 0

            col_kpi1.markdown(f"""<div class="metric-container"><div class="metric-value">R$ {total_vendas:,.2f}</div><div class="metric-label">Valor Total</div></div>""", unsafe_allow_html=True)
            col_kpi2.markdown(f"""<div class="metric-container"><div class="metric-value">{total_peso:,.2f} kg</div><div class="metric-label">Peso Total</div></div>""", unsafe_allow_html=True)
            col_kpi3.markdown(f"""<div class="metric-container"><div class="metric-value">{total_pedidos}</div><div class="metric-label">Pedidos</div></div>""", unsafe_allow_html=True)
            col_kpi4.markdown(f"""<div class="metric-container"><div class="metric-value">R$ {ticket_medio:,.2f}</div><div class="metric-label">Ticket Médio</div></div>""", unsafe_allow_html=True)
            
            st.divider()

            # --- Gráficos (Tema Claro) ---
            col_g1, col_g2 = st.columns(2)
            
            with col_g1:
                st.subheader("Faturamento por Região")
                group_regiao = df_filtered.groupby('Regiao_Bipe')['Vlr_Atendido'].sum().reset_index()
                fig_regiao = px.pie(group_regiao, values='Vlr_Atendido', names='Regiao_Bipe', hole=0.4, color_discrete_sequence=px.colors.sequential.RdBu)
                fig_regiao.update_layout(template="plotly_white")
                st.plotly_chart(fig_regiao, use_container_width=True)
                
            with col_g2:
                st.subheader("Top 10 Cidades (Valor)")
                group_cidade = df_filtered.groupby('Cidade')['Vlr_Atendido'].sum().reset_index().sort_values('Vlr_Atendido', ascending=False).head(10)
                fig_cidade = px.bar(group_cidade, x='Vlr_Atendido', y='Cidade', orientation='h', color='Vlr_Atendido', color_continuous_scale='Tealgrn')
                fig_cidade.update_layout(template="plotly_white", yaxis=dict(autorange="reversed"))
                st.plotly_chart(fig_cidade, use_container_width=True)

            col_g3, col_g4 = st.columns(2)
            
            with col_g3:
                st.subheader("Pedidos por RCA")
                group_rca = df_filtered.groupby('RCA')['N_Pedido'].count().reset_index().sort_values('N_Pedido', ascending=False).head(15)
                # Converter RCA para string categórica para o gráfico
                group_rca['RCA'] = group_rca['RCA'].astype(str)
                fig_rca = px.bar(group_rca, x='RCA', y='N_Pedido', color='N_Pedido', color_continuous_scale='Blues')
                fig_rca.update_layout(template="plotly_white")
                st.plotly_chart(fig_rca, use_container_width=True)
                
            with col_g4:
                st.subheader("Peso por Praça")
                group_praca = df_filtered.groupby('Praca')['Peso_Total'].sum().reset_index().sort_values('Peso_Total', ascending=False).head(10)
                fig_praca = px.bar(group_praca, x='Praca', y='Peso_Total', color='Peso_Total', color_continuous_scale='Magma')
                fig_praca.update_layout(template="plotly_white")
                st.plotly_chart(fig_praca, use_container_width=True)

            # --- Resumo por Região ---
            st.subheader("📊 Resumo por Região")
            resumo_regiao = df_filtered.groupby('Regiao_Bipe').agg({
                'N_Pedido': 'nunique',
                'Vlr_Atendido': 'sum',
                'Peso_Total': 'sum'
            }).reset_index()
            resumo_regiao.columns = ['Região', 'Qtd Pedidos', 'Valor Total (R$)', 'Peso Total (kg)']
            resumo_regiao['Valor Total (R$)'] = resumo_regiao['Valor Total (R$)'].apply(lambda x: f"R$ {x:,.2f}")
            resumo_regiao['Peso Total (kg)'] = resumo_regiao['Peso Total (kg)'].apply(lambda x: f"{x:,.2f}")
            st.dataframe(resumo_regiao, use_container_width=True, hide_index=True)
            
            # --- Tabela Detalhada (Solicitação: Data, Pedido, Cliente, Valor, Peso) ---
            with st.expander("🔎 Detalhamento de Entregas (Tabela Completa)"):
                st.dataframe(
                    df_filtered[['Data', 'N_Pedido', 'Cliente', 'Cidade', 'Vlr_Atendido', 'Peso_Total']]
                    .sort_values('Data', ascending=False),
                    use_container_width=True,
                    column_config={
                        "Data": st.column_config.DateColumn("Data", format="DD/MM/YYYY"),
                        "N_Pedido": st.column_config.NumberColumn("Nº Pedido", format="%d"),
                        "Vlr_Atendido": st.column_config.NumberColumn("Valor Atendido", format="R$ %.2f"),
                        "Peso_Total": st.column_config.NumberColumn("Peso Total", format="%.2f kg")
                    }
                )
            
            # --- Tabela de Dados Grupados ---
            with st.expander("📋 Ver Dados Brutos"):
                df_grouped = df_filtered.groupby(['RCA', 'Cidade'])[['Vlr_Atendido', 'Peso_Total']].sum().reset_index()
                st.dataframe(
                    df_grouped.sort_values('Vlr_Atendido', ascending=False), 
                    use_container_width=True,
                    column_config={
                        "Vlr_Atendido": st.column_config.NumberColumn("Valor Atendido", format="R$ %.2f"),
                        "Peso_Total": st.column_config.NumberColumn("Peso Total", format="%.2f kg")
                    }
                )
            
            # --- Integração com Roteirizador ---
            st.divider()
            col_send1, col_send2 = st.columns([3, 1])
            with col_send1:
                st.info("💡 Dica: Filtre por 'Carregamento' ou 'Região' e envie as cidades diretamente para o roteirizador.")
            with col_send2:
                if st.button("🗺️ Enviar para Roteirizador", type="primary"):
                    cidades_unicas = sorted(df_filtered['Cidade'].unique().tolist())
                    # Prepara o texto, sugerindo adicionar o CD no topo
                    lista_texto = "ADICIONE_PONTO_DE_PARTIDA_AQUI\n" + "\n".join(cidades_unicas)
                    st.session_state['router_input_text'] = lista_texto
                    st.toast(f"{len(cidades_unicas)} cidades enviadas! Vá para a aba 'Roteirizador'.", icon="✅")

            # --- Relatório de Mercadorias Atrasadas (Carregamento 0) ---
            st.divider()
            st.subheader("⏳ Pendências: Carregamento 0 (+5 dias)")
            
            # Garantir N_Car numérico para verificação
            df['N_Car_Check'] = pd.to_numeric(df['N_Car'], errors='coerce').fillna(-1)
            
            # Definir data de referência (Hoje)
            top_date = pd.to_datetime("today").normalize()

            # Filtros para Atrasos:
            # 1. Carregamento 0
            # 2. Respeitar filtros de Região e RCA ativos (mas ignorar filtro de data da sidebar para mostrar histórico)
            mask_atraso = (df['N_Car_Check'] == 0)
            
            if selected_regioes:
                mask_atraso &= df['Regiao_Bipe'].isin(selected_regioes)
            if selected_rcas:
                mask_atraso &= df['RCA'].isin(selected_rcas)
            
            df_check_delay = df[mask_atraso].copy()
            
            if not df_check_delay.empty:
                # Calcular dias
                df_check_delay['Dias_Atraso'] = (top_date - df_check_delay['Data']).dt.days
                
                # Filtrar > 5 dias
                df_overdue = df_check_delay[df_check_delay['Dias_Atraso'] > 5]
                
                if not df_overdue.empty:
                    st.error(f"🚨 Ação Necessária: {len(df_overdue)} pedidos parados no Carregamento 0 há mais de 5 dias!")
                    st.dataframe(
                        df_overdue[['Data', 'N_Pedido', 'Cliente', 'Cidade', 'RCA', 'Dias_Atraso', 'Vlr_Atendido', 'Peso_Total']]
                        .sort_values('Dias_Atraso', ascending=False),
                        use_container_width=True,
                        column_config={
                            "Data": st.column_config.DateColumn("Data Pedido", format="DD/MM/YYYY"),
                            "Vlr_Atendido": st.column_config.NumberColumn("Valor", format="R$ %.2f"),
                            "Peso_Total": st.column_config.NumberColumn("Peso (kg)", format="%.2f")
                        }
                    )
                    
                    # Gráfico de Atrasos por Região
                    st.markdown("### Impacto de Atrasos por Região")
                    
                    group_atraso_regiao = df_overdue.groupby('Regiao_Bipe')['N_Pedido'].nunique().reset_index().sort_values('N_Pedido', ascending=False)
                    
                    fig_atraso = px.bar(
                        group_atraso_regiao, 
                        x='Regiao_Bipe', 
                        y='N_Pedido', 
                        text='N_Pedido',
                        color='N_Pedido',
                        color_continuous_scale='Reds',
                        labels={'Regiao_Bipe': 'Região', 'N_Pedido': 'Qtd. Pedidos Atrasados'},
                        title="Quantidade de Pedidos Atrasados por Região"
                    )
                    fig_atraso.update_traces(textposition='outside')
                    fig_atraso.update_layout(template="plotly_white", height=400)
                    st.plotly_chart(fig_atraso, use_container_width=True)
                else:
                    st.success("✅ Nenhuma pendência crítica (> 5 dias) no Carregamento 0 para os filtros selecionados.")
            else:
                st.success("✅ Nenhuma pendência de Carregamento 0 identificada.")

        except Exception as e:
            st.error(f"Erro ao processar arquivos: {e}")
            st.info("Verifique se o formato do arquivo Entregas.txt está correto (CSV delimitado por vírgula) e se o arquivo de Municípios é um Excel válido.")
    else:
        st.info("👆 Por favor, carregue os arquivos de Entregas e Municípios para visualizar os indicadores.")


# ==========================================
# ABA 2: ROTEIRIZADOR
# ==========================================
with tab2:
    # --- Inicialização de Estado da Rota ---
    if 'route_data' not in st.session_state:
        st.session_state['route_data'] = None
    if 'route_coords' not in st.session_state:
        st.session_state['route_coords'] = []
    if 'valid_locations' not in st.session_state:
        st.session_state['valid_locations'] = []
    
    # Texto padrão ou vindo do dashboard
    default_text = "São Paulo\nCampinas\nJundiaí\nSorocaba"
    if 'router_input_text' in st.session_state:
        default_text = st.session_state['router_input_text']

    col_rot1, col_rot2 = st.columns([1, 2])
    
    with col_rot1:
        st.info("Digite as cidades abaixo. **A primeira linha será o ponto de partida.**")
        
        input_text = st.text_area(
            "Lista de Cidades (uma por linha):",
            value=default_text,
            height=300,
            key="router_input_area"
        )
        
        optimize = st.checkbox("Otimizar Ordem (Vizinho + Próximo)", value=True)
        return_to_start = st.checkbox("Retornar ao início", value=False)
        
        if st.button("🚀 Gerar Rota", type="primary"):
            cities = [city.strip() for city in input_text.split('\n') if city.strip()]
            
            if len(cities) < 2:
                st.warning("⚠️ Precisa de pelo menos 2 cidades.")
            else:
                with st.spinner("Calculando rota..."):
                    locs = []
                    errors = []
                    prog_bar = st.progress(0)
                    for i, city in enumerate(cities):
                        l = get_location(city)
                        if l:
                            locs.append({"name": city, "coords": (l.latitude, l.longitude), "address": l.address})
                        else:
                            errors.append(city)
                        prog_bar.progress((i + 1) / len(cities))
                    
                    if errors:
                        st.error(f"Não encontrado: {', '.join(errors)}")
                    
                    if len(locs) >= 2:
                        if optimize:
                            route_order = optimize_route_nearest_neighbor(locs)
                        else:
                            route_order = locs
                        
                        if return_to_start:
                            route_order.append(route_order[0])
                            
                        r_coords = [s['coords'] for s in route_order]
                        osrm_res = get_osrm_route(r_coords)
                        
                        st.session_state['valid_locations'] = route_order
                        st.session_state['route_coords'] = r_coords
                        st.session_state['route_data'] = osrm_res

    with col_rot2:
        if st.session_state['valid_locations']:
            route_order = st.session_state['valid_locations']
            route_coords = st.session_state['route_coords']
            osrm_data = st.session_state['route_data']
            
            # Mapa
            avg_lat = sum(p[0] for p in route_coords)/len(route_coords)
            avg_lon = sum(p[1] for p in route_coords)/len(route_coords)
            m = folium.Map(location=[avg_lat, avg_lon], zoom_start=8, tiles="CartoDB dark_matter")
            
            if osrm_data and 'geometry' in osrm_data:
                folium.GeoJson(
                    osrm_data['geometry'],
                    style_function=lambda x: {'color': '#00d4ff', 'weight': 5, 'opacity': 0.8}
                ).add_to(m)
                dist_km = osrm_data['distance'] / 1000
                st.success(f"Distância: {dist_km:.1f} km")
            else:
                folium.PolyLine(route_coords, color="#00d4ff").add_to(m)
            
            for i, stop in enumerate(route_order):
                # Ícones simples
                icon_color = "green" if i==0 else "red" if i==len(route_order)-1 else "blue"
                folium.Marker(
                    stop['coords'], 
                    tooltip=f"{i+1}. {stop['name']}",
                    icon=folium.Icon(color=icon_color, icon="info-sign")
                ).add_to(m)
            
            st_folium(m, width="100%", height=500)
            
            # Listagem
            st.write("---")
            st.subheader("Sequência")
            rota_txt = " -> ".join([s['name'] for s in route_order])
            st.caption(rota_txt)

# ==========================================
# ABA 3: ROMANEIO
# ==========================================
with tab3:
    if df is not None:
        col_rom1, col_rom2 = st.columns([1, 2])
        
        with col_rom1:
            st.subheader("Filtros Romaneio")
            # Filtro Região (Multiselect)
            regioes_rom = sorted(list(df['Regiao_Bipe'].dropna().unique()))
            selected_regioes_rom = st.multiselect("Selecione a Região:", options=regioes_rom)
            
            # Filtro Data
            min_date = df['Data'].min()
            max_date = df['Data'].max()
            date_range_rom = None
            
            if pd.notnull(min_date) and pd.notnull(max_date):
                date_range_rom = st.date_input(
                    "Período",
                    value=(min_date, max_date),
                    min_value=min_date,
                    max_value=max_date,
                    key="date_rom"
                )

            # Filtrar dados da região primeiro
            if selected_regioes_rom:
                df_rom = df[df['Regiao_Bipe'].isin(selected_regioes_rom)].copy()
            else:
                df_rom = df.copy()
            
            # Aplicar filtro de Data
            if date_range_rom and len(date_range_rom) == 2:
                 df_rom = df_rom[
                    (df_rom['Data'].dt.date >= date_range_rom[0]) & 
                    (df_rom['Data'].dt.date <= date_range_rom[1])
                ]

            # Filtro N_Car (após filtro de região e data)
            # Excluir Carregamento 0 das opções e da tabela
            df_rom['N_Car_Num'] = pd.to_numeric(df_rom['N_Car'], errors='coerce').fillna(0)
            df_rom = df_rom[df_rom['N_Car_Num'] != 0]

            available_cars = sorted([str(x) for x in df_rom['N_Car'].unique()])
            selected_cars_rom = st.multiselect(
                "Nº Carregamento",
                options=available_cars,
                key="cars_rom"
            )

            # Aplicar filtro N_Car Multiselect
            if selected_cars_rom:
                df_rom = df_rom[df_rom['N_Car'].astype(str).isin(selected_cars_rom)]
            
            # Agrupar por Romaneio (N_Car)
            # Incluindo Data (assumindo a primeira data encontrada para o romaneio)
            romaneios_grupo = df_rom.groupby('N_Car').agg({
                'Data': 'first',
                'Vlr_Atendido': 'sum',
                'Peso_Total': 'sum'
            }).reset_index()
            
            st.metric("Total de Romaneios", len(romaneios_grupo))
            st.metric("Total Financeiro (Região)", f"R$ {df_rom['Vlr_Atendido'].sum():,.2f}")
            st.metric("Peso Total (Região)", f"{df_rom['Peso_Total'].sum():,.2f} kg")
        
        with col_rom2:
            st.subheader("Lista de Romaneios")
            st.dataframe(
                romaneios_grupo.sort_values('Vlr_Atendido', ascending=False),
                use_container_width=True,
                column_config={
                    "N_Car": st.column_config.TextColumn("Nº Romaneio"),
                    "Data": st.column_config.DateColumn("Data", format="DD/MM/YYYY"),
                    "Vlr_Atendido": st.column_config.NumberColumn("Valor Total", format="R$ %.2f"),
                    "Peso_Total": st.column_config.NumberColumn("Peso Total", format="%.2f kg")
                }
            )
        
        st.divider()
        
        # Gráfico Geral: Valor de Envio por Região (Romaneios > 200)
        # O gráfico obedece ao fitro de DATA, mas mantém a visão global (todas as regiões) para comparação
        st.subheader("📊 Valor de Envio por Região (Apenas Romaneios > 200)")
        
        # Preparar dados globais para o gráfico
        df_chart = df.copy()
        
        # 1. Aplicar Filtro de Região (se selecionado)
        if selected_regioes_rom:
            df_chart = df_chart[df_chart['Regiao_Bipe'].isin(selected_regioes_rom)]

        # 2. Aplicar Filtro de Data (se selecionado)
        if date_range_rom and len(date_range_rom) == 2:
            df_chart = df_chart[
                (df_chart['Data'].dt.date >= date_range_rom[0]) & 
                (df_chart['Data'].dt.date <= date_range_rom[1])
            ]
            
        # 2. Remover Carregamento 0
        df_chart['N_Car_Num'] = pd.to_numeric(df_chart['N_Car'], errors='coerce').fillna(0)
        df_chart = df_chart[df_chart['N_Car_Num'] != 0]
        
        # 3. Filtrar > 200 (Regra do Gráfico)
        df_over_200 = df_chart[df_chart['N_Car_Num'] > 200]
        
        if not df_over_200.empty:
            group_chart = df_over_200.groupby('Regiao_Bipe')['Vlr_Atendido'].sum().reset_index().sort_values('Vlr_Atendido', ascending=False)
            
            fig_rom_chart = px.bar(
                group_chart,
                x='Regiao_Bipe',
                y='Vlr_Atendido',
                text='Vlr_Atendido',
                color='Vlr_Atendido',
                color_continuous_scale='Viridis',
                labels={'Regiao_Bipe': 'Região', 'Vlr_Atendido': 'Valor Total (R$)'},
                title="Soma de Vlr_Atendido por Região (Romaneios > 200)"
            )
            fig_rom_chart.update_traces(texttemplate='R$ %{text:.2s}', textposition='outside')
            fig_rom_chart.update_layout(template="plotly_white", height=500)
            st.plotly_chart(fig_rom_chart, use_container_width=True)
        else:
            st.info("Nenhum dado encontrado para os filtros aplicados (Carregamento > 200 e Período selecionado).")
            
    else:
        st.info("👆 Por favor, carregue os arquivos de dados para visualizar esta aba.")
