import pandas as pd
import numpy as np
import janitor
import logging

logger = logging.getLogger(__name__)

# ===========
# CONSTANTES
# ===========
COL_ALTERNATIVAS = [
    "ASO_IDENTIFICACION",
    "FACT_PAGARE",
    "ALTERNATIVA",
    "FECHA_APLICACION",
]

COLS_INFOOBL = [
    "PERIODO",
    "ASO_IDENTIFICACION",
    "PAGARE",
    "LINEA_CREDITO",
    "PRODUCTO",
    "SALDO_TOTAL",
    "CAPITAL_VENCIDO",
    "CAPITAL_X_VENCER",
    "VALOR_CUOTAS_MORA",
    "SALDO_CAPITAL",
    "ESTADO_CREDITO",
    "FEC_ACTUALIZACION",
    "FEC_APERTURA",
    "FEC_VENCIMIENTO",
    "TASA_INICIAL",
]

COLS_FACTURACION = [
    "FACT_NUMERO_PAGARE",
    "FACT_VALOR_CUENTA_COBRAR",
    "FACT_INTERES_MORA_DIA",
    "FACT_INTERES_MORA_CORTE",
    "FACT_DIAS_DE_MORA",
    "FACT_NUMERO_CUOTAS_ATRASADAS",
    "FACT_CUOTA_PAGADA",
    "FACT_CUOTAS_PACTADAS",
    "FACT_FECHA_CREA",
]

COLS_ASOCIADO = [
    "ASO_IDENTIFICACION",
    "ASO_NOMBRE_COMPLETO",
    "ESTM_CODIGO",
    "ASO_FECHA_CAMBIO_ESTADO_MULT",
]

COLS_ESTADOS_MULTIACTIVA = [
    "ESTM_CODIGO",
    "ESTM_NOMBRE",
]

COLS_SALIDA = [
    "PERIODO",
    "ASO_IDENTIFICACION",
    "ASO_NOMBRE_COMPLETO",
    "PAGARE",
    "LINEA_CREDITO",
    "PRODUCTO",
    "SALDO_SIN_FACTURAR",
    "VALOR_VENCIDO",
    "CXC",
    "CUOTA_MES",
    "FACT_INTERES_MORA_DIA",
    "FACT_INTERES_MORA_CORTE",
    "VALOR_TOTAL_A_PAGAR",
    "SALDO_CAPITAL",
    "INTERESES_TOTALES",
    "SALDO_TOTAL",
    "VENCIDO_TOTAL",
    "FACT_DIAS_DE_MORA",
    "CUOTAS_ATRASADAS",
    "CUOTAS_PAGADAS",
    "CUOTAS_PENDIENTES",
    "CUOTAS_PACTADAS",
    "ESTADO_CREDITO",
    "ESTM_NOMBRE",
    "ASO_FECHA_CAMBIO_ESTADO_MULT",
    "FACT_FECHA_CREA",
    "FEC_ACTUALIZACION",
    "FECHA_DESEMBOLSO",
    "FECHA_CIERRE",
    "TASA_NOMINAL_ANUAL",
]

COL_NOMBRE = [
    "ASO_PRIMER_NOMBRE", 
    "ASO_SEGUNDO_NOMBRE",
    "ASO_PRIMER_APELLIDO",
    "ASO_SEGUNDO_APELLIDO",
]

def _construir_llave(pagare: pd.Series) -> pd.Series:
    """
    Construye la LLAVE de una obligación a partir del pagaré, para agrupar
    todas sus versiones/renovaciones bajo una sola clave.

    Regla: si el pagaré tiene 8 dígitos, se toman los primeros 7 + '0';
    si no, los primeros 8 + '00'.

    Parameters
    ----------
    pagare : pd.Series
        Números de pagaré (int, float o str numérico).

    Returns
    -------
    pd.Series
        LLAVE como int, con el mismo índice que `pagare`.

    Raises
    ------
    ValueError
        Si algún pagaré es nulo o no es numérico.
    """
    pagare_str = pd.to_numeric(pagare, errors="raise").astype("Int64").astype(str)

    llave = np.where(
        pagare_str.str.len() == 8,
        pagare_str.str[:7] + '0',
        pagare_str.str[:8] + '00',
    )

    return pd.Series(llave, index=pagare.index).astype(int)


def _construir_creditos_raw(
    creditos_files: dict[str, pd.DataFrame],
    cfg: dict,
) -> pd.DataFrame:
    """
    Construye la base inicial de créditos a partir de los archivos
    extraídos del datalake (bronze-zona-a). Replica en pandas el query
    SQL original sobre GRC.

    Pasos aplicados (en este orden):
        - Toma COLS_INFOOBL de `creditos_files['info']` como base.
        - Left join con `creditos_files['facturacion']` (PAGARE =
          FACT_NUMERO_PAGARE), luego con `creditos_files['asociados']`
          (ASO_IDENTIFICACION) y luego con `creditos_files['estados']`
          (ESTM_CODIGO). Los tres merges usan `validate='many_to_one'`.
        - Renombra las columnas según la unión de todos los
          `cfg['creditos_blob'][<fuente>]['renombrar']`. Se renombra ANTES
          de calcular para no pisar SALDO_TOTAL de INFOOBL (saldo sin
          facturar) con el SALDO_TOTAL calculado.
        - Calcula, con los nombres ya renombrados:
            SALDO_TOTAL       = SALDO_SIN_FACTURAR + VALOR_VENCIDO + CXC
                                + CUOTA_MES + FACT_INTERES_MORA_DIA
            INTERESES_TOTALES = SALDO_TOTAL - SALDO_CAPITAL
            VENCIDO_TOTAL     = VALOR_VENCIDO + FACT_INTERES_MORA_DIA
            CUOTAS_PENDIENTES = CUOTAS_PACTADAS - CUOTAS_PAGADAS
          Los NaN se propagan (un crédito sin facturación queda con
          SALDO_TOTAL, INTERESES_TOTALES y VENCIDO_TOTAL en NaN), igual
          que los NULL en el SQL.
        - Selecciona y ordena las columnas según COLS_SALIDA.

    Parameters
    ----------
    creditos_files : dict[str, pd.DataFrame]
        Archivos extraídos. Debe traer las llaves 'info', 'facturacion',
        'asociados' y 'estados', con al menos las columnas de
        COLS_INFOOBL, COLS_FACTURACION, COLS_ASOCIADO y
        COLS_ESTADOS_MULTIACTIVA respectivamente.
    cfg : dict
        Configuración del proceso. Se usa `cfg['creditos_blob']`: un dict
        por fuente, cada uno con una llave opcional 'renombrar'
        ({nombre_origen: nombre_final}).

    Returns
    -------
    pd.DataFrame
        Base de créditos con las columnas de COLS_SALIDA, en ese orden.
        Una fila por registro de INFOOBL.

    Raises
    ------
    KeyError
        Si falta una llave en `creditos_files` o `cfg`, una columna de
        las listas COLS_* en su fuente, una columna origen de los
        renombres (`rename(errors='raise')`) o una columna usada en los
        cálculos.
    pandas.errors.MergeError
        Si facturación, asociados o estados traen llaves de join
        repetidas.
    ValueError
        Si después de los cálculos falta alguna columna de COLS_SALIDA.
    """

    logger.info("Construyendo base de creditos a partir de archivos extraidos")
    creditos = creditos_files["info"][COLS_INFOOBL].copy()

    renombres = {}
    for spec in cfg["creditos_blob"].values():
        renombres.update(spec.get("renombrar", {}))
        
    # --- Se crea la columna nombre_completo en asociados --- #
    asociados = (
        creditos_files["asociados"]
        .assign(
            ASO_NOMBRE_COMPLETO =  lambda d:
                d[COL_NOMBRE[0]].str.cat(
                    d[COL_NOMBRE[1:]], sep=" ", na_rep="", 
                ).str.strip()
        )
        .drop_duplicates(subset="ASO_IDENTIFICACION", keep="first")
    )

    # --- Nos traemos las columnas de cada tabla --- #
    # validate="many_to_one" revienta si la tabla derecha tiene llaves repetidas,
    # en vez de multiplicar filas en silencio.
    creditos = (
        creditos
        .merge(
            right=creditos_files["facturacion"][COLS_FACTURACION],
            how="left",
            left_on="PAGARE",
            right_on="FACT_NUMERO_PAGARE",
            validate="many_to_one",
        )
        .drop(columns="FACT_NUMERO_PAGARE")
        .merge(
            right=asociados[COLS_ASOCIADO],
            how="left",
            on="ASO_IDENTIFICACION",
            validate="many_to_one",
        )
        .merge(
            right=creditos_files["estados"][COLS_ESTADOS_MULTIACTIVA],
            how="left",
            on="ESTM_CODIGO",
            validate="many_to_one",
        )
    )

    # --- Renombres (antes de calcular) --- #
    # errors="raise" lanza KeyError si alguna columna del cfg no existe.
    creditos = creditos.rename(columns=renombres, errors="raise")

    # --- Columnas calculadas (con nombres finales) --- #
    # assign evalua en orden: INTERESES_TOTALES usa el SALDO_TOTAL recien calculado.
    creditos = creditos.assign(
        SALDO_TOTAL=lambda df: (
            df["SALDO_SIN_FACTURAR"]
            + df["VALOR_VENCIDO"]
            + df["CXC"]
            + df["CUOTA_MES"]
            + df["FACT_INTERES_MORA_DIA"]
        ),
        INTERESES_TOTALES=lambda df: df["SALDO_TOTAL"] - df["SALDO_CAPITAL"],
        VENCIDO_TOTAL=lambda df: df["VALOR_VENCIDO"] + df["FACT_INTERES_MORA_DIA"],
        CUOTAS_PENDIENTES=lambda df: df["CUOTAS_PACTADAS"] - df["CUOTAS_PAGADAS"],
    )

    # --- Seleccion y orden final --- #
    col_faltantes = [c for c in COLS_SALIDA if c not in creditos.columns]
    if col_faltantes:
        raise ValueError(
            f"Las siguientes columnas de salida no se encuentran en la base de creditos: {col_faltantes}"
        )

    creditos = creditos[COLS_SALIDA]

    logger.info(
        "Base de creditos construida con %d filas y %d columnas",
        creditos.shape[0],
        creditos.shape[1],
    )

    return creditos

# ==================
# PREPARACION DATOS
# ==================

def preparar_creditos(
    creditos_files:dict[str, pd.DataFrame],
    cfg:dict[str, dict],
) -> pd.DataFrame:

    """
    Prepara la cartera de créditos cooperativos: construye la base cruda,
    calcula la tasa efectiva, la edad de mora inicial (corregida contra
    cuotas atrasadas) y las banderas de cláusula aceleratoria y cierre de
    obligación, normaliza las fechas y deduplica las versiones de una
    misma obligación.

    Pasos aplicados:
        - Construye la base cruda con `_construir_creditos_raw`.
        - Descarta los créditos con FACT_DIAS_DE_MORA nulo (sin
          facturación) y reinicia el índice.
        - Calcula TASA_EFECTIVA_ANUAL (en %) a partir de
          TASA_NOMINAL_ANUAL (en %), con capitalización mensual:
          ((1 + TASA_NOMINAL_ANUAL / 100 / 12) ** 12 - 1) * 100.
        - Calcula EDAD_DE_MORA_INI como ceil(FACT_DIAS_DE_MORA / 30)
          (equivalente al `cut()` en tramos de 30 días del script R) y la
          corrige contra CUOTAS_ATRASADAS: si el tramo calculado queda por
          debajo de CUOTAS_ATRASADAS, o exactamente 1 por encima, se
          reemplaza por CUOTAS_ATRASADAS.
        - Calcula las banderas (1 / 0):
            CLAUSULA_ACELERATORIA = 1 si
                SALDO_TOTAL - VENCIDO_TOTAL <= 10.000,
                EDAD_DE_MORA_INI > CUOTAS_ATRASADAS y
                CUOTAS_ATRASADAS < CUOTAS_PENDIENTES.
            CIERRE_OBLIGACION = 1 si
                SALDO_TOTAL - VENCIDO_TOTAL <= 10.000,
                EDAD_DE_MORA_INI >= CUOTAS_ATRASADAS y
                CUOTAS_ATRASADAS == CUOTAS_PENDIENTES.
        - Convierte a datetime ASO_FECHA_CAMBIO_ESTADO_MULT,
          FECHA_DESEMBOLSO y FECHA_CIERRE (`errors='coerce'`: las fechas
          inválidas quedan en NaT en vez de romper el proceso).
        - Construye LLAVE a partir de PAGARE con `_construir_llave` (misma
          regla que `build_exclusiones`), para agrupar las
          versiones/renovaciones de una misma obligación, y toma como
          versión los dos últimos dígitos de PAGARE.
        - Deduplica por (ASO_IDENTIFICACION, LLAVE): conserva las filas que
          son a la vez la versión más reciente (version == max(version)) y
          la de menor mora (FACT_DIAS_DE_MORA == min(FACT_DIAS_DE_MORA))
          del grupo. Si ninguna fila cumple ambas condiciones, el grupo
          completo se pierde (mismo comportamiento que el `filter()`
          original en R). Si varias filas empatan en ambas, se conservan
          todas.

    Parameters
    ----------
    creditos_files : dict[str, pd.DataFrame]
        Archivos extraídos del datalake. Ver `_construir_creditos_raw`.
    cfg : dict[str, dict]
        Configuración del proceso. Ver `_construir_creditos_raw`.

    Returns
    -------
    pd.DataFrame
        Créditos con las columnas de COLS_SALIDA más TASA_EFECTIVA_ANUAL,
        EDAD_DE_MORA_INI, CLAUSULA_ACELERATORIA, CIERRE_OBLIGACION y
        LLAVE, con las fechas normalizadas. En general una fila por
        (ASO_IDENTIFICACION, LLAVE), salvo empates en la deduplicación.

    Raises
    ------
    KeyError, ValueError, pandas.errors.MergeError
        Los que lance `_construir_creditos_raw`.
    ValueError
        Si PAGARE trae nulos o valores no numéricos (falla la
        construcción de LLAVE o de la versión).
    """

    # --- Creando base inicial de creditos --- #

    creditos_raw = _construir_creditos_raw(creditos_files=creditos_files, cfg=cfg)

    # --- Creacion de columnas --- #

    ## --- TASA_EFECTIVA_ANUAL y EDAD_MORA_INICIAL --- ##
    creditos = (
        creditos_raw
        .dropna(
            subset=['FACT_DIAS_DE_MORA'],
            axis=0,
            ignore_index=True,
        )
        .assign(
            tasa_nominal_decimal = lambda df:
                df['TASA_NOMINAL_ANUAL'] / 100,
            TASA_EFECTIVA_ANUAL = lambda df:
                ((1 + (df['tasa_nominal_decimal']/12))**12 - 1).mul(100),
            EDAD_DE_MORA_INI = lambda df:
                np.ceil(df['FACT_DIAS_DE_MORA'] / 30).astype(int),
            EDAD_MORA_INI = lambda df:
                np.where(
                    (df['EDAD_DE_MORA_INI'] < df['CUOTAS_ATRASADAS']) | (df['EDAD_DE_MORA_INI'] - df['CUOTAS_ATRASADAS'] == 1),
                    df['CUOTAS_ATRASADAS'],
                    df['EDAD_DE_MORA_INI']
                )
        )
        .drop(
            columns= ['tasa_nominal_decimal','EDAD_DE_MORA_INI'],
        )
        .rename(
            columns={
             'EDAD_MORA_INI': 'EDAD_DE_MORA_INI'
            }
        )
    )

    ## --- CLAUSULA_ACELERATORIA: CIERRE OBLIGACION --- ##

    creditos = (
        creditos
        .assign(
            CLAUSULA_ACELERATORIA = np.where(
                ((creditos['SALDO_TOTAL'] - creditos['VENCIDO_TOTAL'] <= 10_000) &
                (creditos['EDAD_DE_MORA_INI'] > creditos['CUOTAS_ATRASADAS']) &
                (creditos['CUOTAS_ATRASADAS'] < creditos['CUOTAS_PENDIENTES'])),
                1,
                0
            ),
            CIERRE_OBLIGACION = np.where(
                ((creditos['SALDO_TOTAL'] - creditos['VENCIDO_TOTAL'] <= 10_000) &
                (creditos['EDAD_DE_MORA_INI'] >= creditos['CUOTAS_ATRASADAS']) &
                (creditos['CUOTAS_ATRASADAS'] == creditos['CUOTAS_PENDIENTES'])),
                1,
                0
            ),
        )
    )

    # --- Se aseguran tipos: Columnas DateTime --- #

    creditos = (
        creditos
        .assign(
            ASO_FECHA_CAMBIO_ESTADO_MULT = pd.to_datetime(
                creditos['ASO_FECHA_CAMBIO_ESTADO_MULT'],
                errors='coerce',
            ),
            FECHA_DESEMBOLSO = pd.to_datetime(
                creditos['FECHA_DESEMBOLSO'],
                errors='coerce',
            ),
            FECHA_CIERRE = pd.to_datetime(
                creditos['FECHA_CIERRE'],
                errors='coerce',
            ),
        )
    )

    # --- Se evitan duplicados: Por version y edad de mora --- #

    creditos = (
        creditos
        .assign(
            LLAVE = _construir_llave(creditos['PAGARE']),
            version = (
                creditos['PAGARE']
                .astype(str)
                .str[-2:]
            ).astype(int),
            max_version = lambda df:
                df.groupby(
                    by = ['ASO_IDENTIFICACION','LLAVE']
                )['version'].transform('max'),
            min_mora = lambda df:
                df.groupby(
                    by=['ASO_IDENTIFICACION', 'LLAVE']
                )['FACT_DIAS_DE_MORA'].transform('min')
        )
        .loc[
            (lambda df:
                (df['version'] == df['max_version']) &
                (df['FACT_DIAS_DE_MORA'] == df['min_mora'])
            ),
            lambda df:
                [c for c in df.columns if c not in ('version', 'max_version', 'min_mora')]
        ]
    )

    return creditos

def _filtrar_alternativa_credito(
    common_files: dict[str, pd.DataFrame],
    alternativa: str,
) -> pd.DataFrame:

    """
    Filtra la base histórica de alternativas (GCC_HIST_ALTERNATIVAS) y
    deja solo los registros de créditos que corresponden a una
    alternativa.

    Pasos aplicados:
        - Valida que `alternativa` coincida exactamente (con mayúsculas y
          minúsculas) con la primera palabra de algún valor de
          ALTERNATIVA en la base histórica, de cualquier proceso.
        - Filtra PROCESO_ORIGEN == 'Creditos' y ALTERNATIVA que contenga
          `alternativa` (sin distinguir mayúsculas ni minúsculas).
        - Se queda con COL_ALTERNATIVAS y reemplaza ALTERNATIVA por
          `alternativa`, para que todas las variantes del texto queden con
          una sola etiqueta.

    Parameters
    ----------
    common_files : dict[str, pd.DataFrame]
        Archivos comunes del proyecto. Debe traer la llave
        'hist_alternativas' con PROCESO_ORIGEN y las columnas de
        COL_ALTERNATIVAS.
    alternativa : str
        Nombre de la alternativa a filtrar (p. ej. 'Alivio',
        'Condonacion').

    Returns
    -------
    pd.DataFrame
        Registros de créditos de esa alternativa, con las columnas de
        COL_ALTERNATIVAS.

    Raises
    ------
    ValueError
        Si `alternativa` no es la primera palabra de ningún valor de
        ALTERNATIVA en la base histórica.
    """

    unicos = common_files["hist_alternativas"]["ALTERNATIVA"].str.split(" ").str[0].unique().tolist()

    if alternativa not in unicos:
        raise ValueError(f"La alternativa: {alternativa} no se encuentra dentro de GCC_HIST_ALTERNATIVAS")

    filtrado = (
        common_files["hist_alternativas"].copy()
        .loc[
            lambda df:
                ((df["PROCESO_ORIGEN"] == "Creditos") & (df["ALTERNATIVA"].str.contains(alternativa, case=False))),
                COL_ALTERNATIVAS
        ]
        .assign(
            ALTERNATIVA = alternativa
        )
    )

    logger.info("%d filas recuperadas de %s en creditos", len(filtrado), alternativa)

    return filtrado

def build_exclusiones(
    common_files: dict[str, pd.DataFrame],
    alternativas: list[str],
) -> pd.DataFrame:

    """
    Construye la base histórica de alternativas aplicadas a créditos
    (alivios, condonaciones, etc.). Más adelante se usa para excluir o
    condicionar asociados en el alivio financiero.

    Pasos aplicados:
        - Llama a `_filtrar_alternativa_credito` por cada alternativa y
          concatena los resultados.
        - Normaliza los nombres de columnas con `janitor.clean_names`
          (mayúsculas, sin tildes).
        - Convierte FACT_PAGARE a texto, pasando por Int64 para quitar el
          '.0' de los floats.
        - Construye LLAVE a partir de FACT_PAGARE con `_construir_llave`.
        - Convierte FECHA_APLICACION a datetime con `errors='raise'`: una
          fecha inválida rompe el proceso en lugar de quedar en NaT, que
          se interpretaría más adelante como "sin alivio previo".
        - Ordena por FECHA_APLICACION descendente (orden estable), para
          que la aplicación más reciente quede primero.

    No deduplica: un mismo crédito puede aparecer varias veces si se le
    aplicó más de una alternativa o la misma varias veces.

    Parameters
    ----------
    common_files : dict[str, pd.DataFrame]
        Archivos comunes del proyecto. Ver `_filtrar_alternativa_credito`.
    alternativas : list[str]
        Alternativas a incluir (p. ej. ['Alivio', 'Condonacion']).

    Returns
    -------
    pd.DataFrame
        Columnas de COL_ALTERNATIVAS más LLAVE (int), con FACT_PAGARE
        como str, ordenado por FECHA_APLICACION descendente.

    Raises
    ------
    ValueError
        Si alguna alternativa no existe (ver
        `_filtrar_alternativa_credito`), si `alternativas` está vacía
        (`pd.concat` sin objetos), si FACT_PAGARE trae nulos o valores
        no numéricos o si FECHA_APLICACION trae fechas inválidas.
    """

    total = []
    for alternativa in alternativas:
        df = _filtrar_alternativa_credito(common_files=common_files, alternativa=alternativa)
        total.append(df)
    exclusiones = pd.concat(total, ignore_index=True)

    exclusiones = (
        janitor.clean_names(
            df=exclusiones,
            case_type='upper',
            strip_accents=True,
        )
        .pipe(
            lambda df:
                df
                .assign(
                    FACT_PAGARE = df["FACT_PAGARE"].astype("Int64").astype(str),
                    LLAVE = lambda df: _construir_llave(df["FACT_PAGARE"]),
                    FECHA_APLICACION = lambda df:
                        pd.to_datetime(df["FECHA_APLICACION"], format="%d/%m/%Y" ,errors="raise"),
                )
        )
        .sort_values(
            by="FECHA_APLICACION",
            ascending=False,
            kind="stable",
        )
    )

    logger.info(
        "Tabla exclusiones creditos: %d registros, %d llaves unicas",
        len(exclusiones),
        exclusiones["LLAVE"].nunique(),
    )

    return exclusiones

def construir_asignacion_inicial(creditos:pd.DataFrame,
                                 demografica:pd.DataFrame) -> pd.DataFrame:

    """
    Enriquece la cartera de créditos con la antigüedad del asociado,
    cruzándola contra la vista demográfica común del proyecto (Bodega BI).

    A diferencia del script R, que trae ANTIGUEDAD con una query propia
    contra GCC, acá se reutiliza `common_files['Demografica']`. Esa vista
    ya se extrae una sola vez para todos los procesos del proyecto (ver
    `extract_commons`) y ya trae `antiguedad_anios` calculada. EDAD,
    regional, zona, etc. no se traen porque ninguna regla de alivio las
    usa.

    Los asociados que no aparecen en la demográfica quedan con ANTIGUEDAD
    en NaN y, por lo tanto, no cumplen las reglas que exigen ANTIGUEDAD
    >= 2 en `calcular_alivio_financiero`.

    Parameters
    ----------
    creditos : pd.DataFrame
        Créditos, resultado de `preparar_creditos`.
    demografica : pd.DataFrame
        Vista demográfica común del proyecto
        (`common_files['Demografica']`), con las columnas Identificacion
        y antiguedad_anios. Debe traer una fila por Identificacion.

    Returns
    -------
    pd.DataFrame
        Los mismos créditos con la columna ANTIGUEDAD (años) agregada.
        Conserva el mismo número de filas que `creditos`.

    Raises
    ------
    ValueError
        Si `demografica` trae identificaciones duplicadas: el join dejaría
        de ser 1:1 y duplicaría créditos.
    """
    if demografica['Identificacion'].duplicated().any():
        raise ValueError(
            "common_files['Demografica'] trae identificaciones duplicadas; "
            "el join contra creditos dejaría de ser 1:1."
        )

    asignacion_inicial = (
        creditos
        .merge(
            right=demografica[['Identificacion', 'antiguedad_anios']],
            how='left',
            left_on='ASO_IDENTIFICACION',
            right_on='Identificacion',
        )
        .drop(columns='Identificacion')
        .rename(columns={'antiguedad_anios': 'ANTIGUEDAD'})
    )

    return asignacion_inicial

def enriquecer_asignacion(
    asignacion: pd.DataFrame,
    exclusiones: pd.DataFrame,
) -> pd.DataFrame:

    """
    Agrega a la asignación las fechas del último alivio y de la última
    condonación aplicados a cada crédito.

    Pasos aplicados:
        - Separa las filas de `exclusiones` con ALTERNATIVA == 'Alivio' y
          ALTERNATIVA == 'Condonacion'.
        - Deduplica cada una por LLAVE, conservando la primera fila. Como
          `build_exclusiones` ordena por FECHA_APLICACION descendente, esa
          es la aplicación más reciente de esa alternativa para el
          crédito. Al deduplicar por separado, un crédito con alivio y
          condonación conserva las dos fechas.
        - Left join de la asignación con cada una por LLAVE
          (`validate='many_to_one'`). La fecha del alivio queda en
          FECHA_APLICACION y la de la condonación en FECHA_CONDONACION.

    Parameters
    ----------
    asignacion : pd.DataFrame
        Resultado de `construir_asignacion_inicial`.
    exclusiones : pd.DataFrame
        Resultado de `build_exclusiones`. Debe haberse construido con las
        alternativas 'Alivio' y 'Condonacion' (los nombres deben coincidir
        exactamente).

    Returns
    -------
    pd.DataFrame
        La asignación con FECHA_APLICACION y FECHA_CONDONACION agregadas
        (NaT si el crédito no tiene esa alternativa). Conserva el mismo
        número de filas que `asignacion`.
    """

    alivio = (
        exclusiones
        .loc[exclusiones["ALTERNATIVA"] == "Alivio", ["LLAVE", "FECHA_APLICACION"]]
        .drop_duplicates(subset="LLAVE", keep="first")
    )
    condonacion = (
        exclusiones
        .loc[exclusiones["ALTERNATIVA"] == "Condonacion", ["LLAVE", "FECHA_APLICACION"]]
        .drop_duplicates(subset="LLAVE", keep="first")
        .rename(columns={"FECHA_APLICACION": "FECHA_CONDONACION"})
    )

    asignacion = (
        asignacion
        .merge(
            right=alivio,
            how="left",
            on="LLAVE",
            validate="many_to_one",
        )
        .merge(
            right=condonacion,
            how="left",
            on="LLAVE",
            validate="many_to_one",
        )
    )

    return asignacion

def calcular_alivio_financiero(
        asignacion: pd.DataFrame,
    ) -> pd.DataFrame:

    """
    Calcula la oferta de ALIVIO_FINANCIERO por tramos de mora, según
    producto, antigüedad, cuotas pagadas/pendientes, fecha de desembolso y
    el historial de condonaciones y alivios previos del crédito.

    Cortes de fecha, recalculados en cada corrida con respecto a
    `pd.Timestamp.today()` (igual que en el script R):
        - Desembolso antiguo: FECHA_DESEMBOLSO hace 180 días o más. Una
          FECHA_DESEMBOLSO en NaT no cumple.
        - Sin condonación reciente: FECHA_CONDONACION hace 365 días o más,
          o sin condonación (NaT).
        - Sin alivio previo: FECHA_APLICACION nula (nunca se le ha
          aplicado un alivio).

    Todos los tramos exigen desembolso antiguo, sin condonación reciente
    y sin alivio previo. Se evalúan en orden y gana el primero que
    coincida (`np.select`, mismo comportamiento que `case_when` en R):
        1. Mora > 60 días, >= 6 cuotas pagadas, producto CRCUOINI o
           CRPATRIM -> '0.5'.
        2. Mora en [61, 90] días  -> '0.35'
        3. Mora en [91, 120] días -> '0.4'
        4. Mora en [121, 150] días -> '0.45'
        5. Mora > 150 días -> '0.5'
           Los tramos 2 a 5 exigen además ANTIGUEDAD >= 2 años, >= 24
           cuotas pagadas, > 6 cuotas pendientes y producto en
           {CRESOLID, CREDIASO, CRCUOINI, REESTCRS, CRPATRIM}.
        - Si no coincide ninguno -> 'No Aplica'.

    Como el tramo 1 es menos exigente que los tramos 2 a 5, un crédito
    CRCUOINI o CRPATRIM que aplique siempre queda en '0.5'.

    No se calculan acá TIPO_MODIFICACION ni CONDONACION (las otras dos
    reglas del script R): no forman parte del alcance de la oferta de
    alivio financiero y dependen de insumos que este módulo no extrae
    (VECTOR de mora histórica, HERRAMIENTAS aplicadas).

    Parameters
    ----------
    asignacion : pd.DataFrame
        Resultado de `enriquecer_asignacion`. FECHA_DESEMBOLSO,
        FECHA_CONDONACION y FECHA_APLICACION deben ser datetime para las
        comparaciones de fecha.

    Returns
    -------
    pd.DataFrame
        El mismo DataFrame de entrada con la columna ALIVIO_FINANCIERO
        agregada (str): '0.35', '0.4', '0.45', '0.5' o 'No Aplica'.
    """
    periodo_desem = pd.Timestamp.today().normalize() - pd.Timedelta(days=180)
    periodo = pd.Timestamp.today().normalize() - pd.Timedelta(days=365)

    dias_mora = asignacion['FACT_DIAS_DE_MORA']
    desembolso_antiguo = asignacion['FECHA_DESEMBOLSO'] <= periodo_desem
    sin_condonacion_reciente = (
        (asignacion['FECHA_CONDONACION'] <= periodo) | asignacion['FECHA_CONDONACION'].isna()
    )
    sin_alivio_previo = asignacion['FECHA_APLICACION'].isna()

    productos_financiero = ['CRESOLID', 'CREDIASO', 'CRCUOINI', 'REESTCRS', 'CRPATRIM']

    condiciones = [
        (dias_mora > 60) &
        (asignacion['CUOTAS_PAGADAS'] >= 6) &
        desembolso_antiguo &
        asignacion['PRODUCTO'].isin(['CRCUOINI', 'CRPATRIM']) &
        sin_condonacion_reciente &
        sin_alivio_previo,

        (dias_mora > 60) & (dias_mora < 91) &
        (asignacion['ANTIGUEDAD'] >= 2) &
        (asignacion['CUOTAS_PAGADAS'] >= 24) &
        desembolso_antiguo &
        asignacion['PRODUCTO'].isin(productos_financiero) &
        sin_condonacion_reciente &
        sin_alivio_previo &
        (asignacion['CUOTAS_PENDIENTES'] > 6),

        (dias_mora > 90) & (dias_mora < 121) &
        (asignacion['ANTIGUEDAD'] >= 2) &
        (asignacion['CUOTAS_PAGADAS'] >= 24) &
        desembolso_antiguo &
        asignacion['PRODUCTO'].isin(productos_financiero) &
        sin_condonacion_reciente &
        sin_alivio_previo &
        (asignacion['CUOTAS_PENDIENTES'] > 6),

        (dias_mora > 120) & (dias_mora < 151) &
        (asignacion['ANTIGUEDAD'] >= 2) &
        (asignacion['CUOTAS_PAGADAS'] >= 24) &
        desembolso_antiguo &
        asignacion['PRODUCTO'].isin(productos_financiero) &
        sin_condonacion_reciente &
        sin_alivio_previo &
        (asignacion['CUOTAS_PENDIENTES'] > 6),

        (dias_mora > 150) &
        (asignacion['ANTIGUEDAD'] >= 2) &
        (asignacion['CUOTAS_PAGADAS'] >= 24) &
        desembolso_antiguo &
        asignacion['PRODUCTO'].isin(productos_financiero) &
        sin_condonacion_reciente &
        sin_alivio_previo &
        (asignacion['CUOTAS_PENDIENTES'] > 6),
    ]

    resultados = [
        '0.5',
        '0.35',
        '0.4',
        '0.45',
        '0.5',
    ]

    asignacion = asignacion.assign(
        ALIVIO_FINANCIERO = np.select(condiciones, resultados, default='No Aplica')
    )
    CREDITOS_APLICA = int(asignacion[asignacion['ALIVIO_FINANCIERO'] != 'No Aplica'].shape[0])
    logger.info('Creditos Aplican Inicialmente: %d', CREDITOS_APLICA)

    return asignacion

def aplicar_ranking_unico(asignacion:pd.DataFrame) -> dict[str,pd.DataFrame]:

    """
    Deja una sola oferta de ALIVIO_FINANCIERO por asociado y construye la
    base de oferta final con los créditos que aplican.

    Pasos aplicados:
        - Deduplica por LLAVE, conservando la primera fila (un crédito con
          codeudor puede aparecer bajo más de un ASO_IDENTIFICACION).
        - Dentro de cada ASO_IDENTIFICACION, rankea los créditos de mayor a
          menor por el puntaje FACT_DIAS_DE_MORA * 1_000_000 + SALDO_TOTAL
          (`rank(method='first')`: los empates se resuelven por orden de
          aparición).
        - Solo el crédito con ranking 1 conserva su ALIVIO_FINANCIERO; el
          resto pasa a 'No Aplica'. Un crédito con puntaje NaN (p. ej.
          SALDO_TOTAL nulo) no recibe ranking y queda en 'No Aplica'.
        - Filtra ALIVIO_FINANCIERO != 'No Aplica' y convierte el valor
          ('0.5', '0.35', etc., que viene de `calcular_alivio_financiero`)
          a PORCENTAJE_CONDONACION (float).
        - Se queda con ASO_IDENTIFICACION, ASO_NOMBRE_COMPLETO, LLAVE y
          PORCENTAJE_CONDONACION.

    No escribe archivos: solo retorna la base de oferta.

    Parameters
    ----------
    asignacion : pd.DataFrame
        Resultado de `calcular_alivio_financiero`.

    Returns
    -------
    dict[str, pd.DataFrame]
        {'Creditos': base_oferta}, donde base_oferta tiene las columnas
        ASO_IDENTIFICACION, ASO_NOMBRE_COMPLETO, LLAVE y
        PORCENTAJE_CONDONACION: una fila por asociado, solo los que
        aplican a alivio.
    """
    asignacion = asignacion.drop_duplicates(subset='LLAVE', keep='first')

    score = asignacion['FACT_DIAS_DE_MORA'] * 1_000_000 + asignacion['SALDO_TOTAL']
    ranking = score.groupby(asignacion['ASO_IDENTIFICACION']).rank(method='first', ascending=False)

    asignacion = asignacion.assign(
        ALIVIO_FINANCIERO = np.where(ranking == 1, asignacion['ALIVIO_FINANCIERO'], 'No Aplica')
    )

    base_oferta = (
        asignacion
        .loc[lambda df: df['ALIVIO_FINANCIERO'] != 'No Aplica']
        .assign(
            PORCENTAJE_CONDONACION = lambda df:
                df['ALIVIO_FINANCIERO'].astype(float)
        )
        [['ASO_IDENTIFICACION',
          'ASO_NOMBRE_COMPLETO',
          'LLAVE',
          'PORCENTAJE_CONDONACION']]

    )
    logger.info('Asociados unicos a los que aplica alivio creditos: %d', len(base_oferta))

    return {'Creditos':base_oferta}