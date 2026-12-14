import pandas as pd
import numpy as np

# ---------------------------------------------------------
# 1. Módulo: Fase 0 (Clasificación de Mercado)
# ---------------------------------------------------------
def calcular_fase_mercado(df: pd.DataFrame, atr_window=14, atr_norm=100, ema_window=200, slope_lookback=10, umbral_slope=0.05):
    df = df.copy()
    
    # Calcular True Range y ATR
    df['H-L'] = df['High'] - df['Low']
    df['H-PC'] = abs(df['High'] - df['Close'].shift(1))
    df['L-PC'] = abs(df['Low'] - df['Close'].shift(1))
    df['TR'] = df[['H-L', 'H-PC', 'L-PC']].max(axis=1)
    df['ATR'] = df['TR'].rolling(atr_window).mean()
    
    # ATR Relativo y Pendiente EMA 200
    df['ATR_Mean'] = df['ATR'].rolling(atr_norm).mean()
    df['ATR_Relativo'] = df['ATR'] / df['ATR_Mean']
    df['EMA200'] = df['Close'].ewm(span=ema_window, adjust=False).mean()
    df['EMA200_Slope'] = (df['EMA200'] - df['EMA200'].shift(slope_lookback)) / df['EMA200'].shift(slope_lookback) * 100
    
    # Clasificación de Fases
    condiciones = [
        (df['EMA200_Slope'] > umbral_slope) & (df['ATR_Relativo'] > 1.0),   
        (df['EMA200_Slope'] > umbral_slope) & (df['ATR_Relativo'] <= 1.0),  
        (df['EMA200_Slope'] < -umbral_slope) & (df['ATR_Relativo'] > 1.0),  
        (df['EMA200_Slope'] < -umbral_slope) & (df['ATR_Relativo'] <= 1.0), 
        (df['EMA200_Slope'].between(-umbral_slope, umbral_slope)) & (df['ATR_Relativo'] > 1.0), 
        (df['EMA200_Slope'].between(-umbral_slope, umbral_slope)) & (df['ATR_Relativo'] <= 1.0) 
    ]
    fases = ['Alcista Fuerte', 'Alcista Débil', 'Bajista Fuerte', 'Bajista Débil', 'Rango Alto', 'Rango Bajo']
    df['Fase_Mercado'] = np.select(condiciones, fases, default='Indefinido')
    return df

# ---------------------------------------------------------
# 2. Módulo: Filtro de Liquidez
# ---------------------------------------------------------
def filtro_liquidez_nodos(precio_actual: float, niveles_liquidez: list, tolerancia=50.0):
    """
    Verifica si el precio está interactuando (dentro de la tolerancia en puntos) 
    con un nivel de liquidez institucional.
    """
    for nivel in niveles_liquidez:
        if abs(precio_actual - nivel) <= tolerancia:
            return True, nivel
    return False, None

# ---------------------------------------------------------
# 3. Módulo de Métricas
# ---------------------------------------------------------
def calcular_metricas(trades):
    if not trades:
        return {"Operaciones": 0, "Win Rate": "0%", "Profit Factor": 0.0, "Max Drawdown": "0.00%"}
    
    ganadoras = [t for t in trades if t['pnl'] > 0]
    perdedoras = [t for t in trades if t['pnl'] <= 0]
    
    gross_profit = sum(t['pnl'] for t in ganadoras)
    gross_loss = abs(sum(t['pnl'] for t in perdedoras))
    
    win_rate = len(ganadoras) / len(trades) * 100
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
    
    # Calcular Drawdown máximo (simplificado en base a operaciones cerradas)
    capital = 100000 # Capital inicial ficticio
    peak = capital
    max_dd = 0
    for t in trades:
        capital += t['pnl']
        if capital > peak:
            peak = capital
        dd = (peak - capital) / peak
        if dd > max_dd:
            max_dd = dd
            
    return {
        "Operaciones": len(trades),
        "Win Rate": f"{win_rate:.2f}%",
        "Profit Factor": round(profit_factor, 2),
        "Max Drawdown": f"{max_dd*100:.2f}%"
    }

# ---------------------------------------------------------
# 4. Orquestador Principal y Backtester Integrado
# ---------------------------------------------------------
def backtest_estrategia(df_velas, niveles_liquidez, usar_filtro_liquidez=False):
    """
    usar_filtro_liquidez (bool): 
    - False = Solo Fases de Mercado (Línea Base). Desactiva el módulo de liquidez en las entradas.
    - True = Fases de Mercado + Liquidez (Confluencia).
    """
    df = calcular_fase_mercado(df_velas)
    
    señales = []
    trades = []
    en_posicion = False
    precio_entrada = 0.0
    
    for i in range(len(df)):
        fase = df['Fase_Mercado'].iloc[i]
        precio = df['Close'].iloc[i]
        
        senal_actual = "NEUTRAL"
        
        # --- LÓGICA DE SALIDA ---
        # Salimos de la compra si la fase cambia a Bajista Fuerte
        if en_posicion and fase == 'Bajista Fuerte':
            pnl = precio - precio_entrada # PnL simple en puntos (1 lote)
            trades.append({'precio_in': precio_entrada, 'precio_out': precio, 'pnl': pnl, 'fase_out': fase})
            en_posicion = False
            senal_actual = "CERRAR_COMPRA"
            
        # --- LÓGICA DE ENTRADA ---
        elif not en_posicion and fase in ['Alcista Fuerte', 'Rango Bajo']:
            # Verificación del Flag de configuración
            if usar_filtro_liquidez:
                hay_liquidez, _ = filtro_liquidez_nodos(precio, niveles_liquidez, tolerancia=50.0)
                if hay_liquidez:
                    senal_actual = "COMPRA"
                    en_posicion = True
                    precio_entrada = precio
                else:
                    senal_actual = "ESPERANDO_LIQUIDEZ"
            else:
                # MODO "SOLO FASES": El filtro de liquidez se bypassa completamente.
                senal_actual = "COMPRA"
                en_posicion = True
                precio_entrada = precio
                
        señales.append(senal_actual)
        
    df['Senal_Estrategia'] = señales
    metricas = calcular_metricas(trades)
    
    return df, metricas

# ---------------------------------------------------------
# EJECUCIÓN DEL SCRIPT
# ---------------------------------------------------------
if __name__ == "__main__":
    print("--- INICIANDO BACKTEST ---")
    
    # 1. Cargar datos
    nombre_archivo = "USTEC_x100z_H4_202506152000_202607240000.csv"
    df_velas = pd.read_csv(nombre_archivo, sep='\t')
    df_velas = df_velas.rename(columns={'<OPEN>': 'Open', '<HIGH>': 'High', '<LOW>': 'Low', '<CLOSE>': 'Close'})
    
    # 2. Niveles de liquidez históricos (Nodos VPVR cerca de los 25k - 27k)
    # Estos representan soporte/resistencias fuertes institucionales.
    niveles_nasdaq_vpvr = [25200.0, 25850.0, 26400.0, 27150.0]
    
    # 3. PRUEBA A: Solo Fases de Mercado (Desactivando liquidez)
    print("\nEjecutando Prueba 1: MODO LÍNEA BASE (Solo Fases de Mercado)...")
    _, metricas_fases = backtest_estrategia(df_velas, niveles_nasdaq_vpvr, usar_filtro_liquidez=False)
    print(metricas_fases)
    
    # 4. PRUEBA B: Fases de Mercado + Niveles VPVR
    print("\nEjecutando Prueba 2: MODO COMBINADO (Fases + Nodos de Liquidez reales)...")
    _, metricas_confluencia = backtest_estrategia(df_velas, niveles_nasdaq_vpvr, usar_filtro_liquidez=True)
    print(metricas_confluencia)